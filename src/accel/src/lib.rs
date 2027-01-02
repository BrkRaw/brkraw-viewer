//! Rust ray-casting kernel for the brkraw viewer 3D view.
//!
//! It reproduces `NumpyRenderer._march` of `brkraw_viewer.core.render3d` pixel by pixel: every pixel is an
//! independent ray, so rays run in parallel with rayon. The Python side prepares all arrays (the
//! `_Prepared` layers, pixel coordinates) and quantizes the returned float accumulators.
mod fit;

use numpy::ndarray::Array2;
use numpy::{IntoPyArray, PyArray2, PyReadonlyArray1, PyReadonlyArray2};
use pyo3::prelude::*;
use pyo3::types::PyTuple;
use rayon::prelude::*;

const MIP: u8 = 0;
const COMPOSITE: u8 = 1;
const SURFACE: u8 = 2;

struct Layer {
    mode: u8,
    opacity: f64,
    flat_f: Vec<f32>,
    flat_i: Vec<i32>,
    vmin: f32,
    span: f32,
    tf_x: Vec<f64>,
    tf_a: Vec<f64>,
    lut: Vec<f32>,
    sel: Vec<bool>,
    colors: Vec<f32>,
    glass: bool,
    glass_alpha: f64,
}

#[derive(Clone, Copy)]
struct Grid {
    nx: usize,
    ny: usize,
    nz: usize,
}

struct Cfg {
    grid: Grid,
    linear: bool,
    step: f64,
    spacing: [f64; 3],
    spacing32: [f32; 3],
    rot: [[f64; 3]; 3],
    rot32: [[f32; 3]; 3],
    center: [f64; 3],
    light: [f32; 3],
    ambient: f32,
    early_stop: f32,
    reference: f64,
    wstep: f64,
}

#[inline]
fn nearest_idx(g: Grid, pos: &[f64; 3]) -> usize {
    let cl = |v: f64, n: usize| -> usize { (v + 0.5).floor().max(0.0).min((n - 1) as f64) as usize };
    let ix = cl(pos[0], g.nx);
    let iy = cl(pos[1], g.ny);
    let iz = cl(pos[2], g.nz);
    (ix * g.ny + iy) * g.nz + iz
}

#[inline]
fn sample_linear(flat: &[f32], g: Grid, pos: &[f64; 3]) -> f32 {
    let clampf = |v: f64, n: usize| v.max(0.0).min((n - 1) as f64);
    let x = clampf(pos[0], g.nx);
    let y = clampf(pos[1], g.ny);
    let z = clampf(pos[2], g.nz);
    let lo = |v: f64, n: usize| -> usize { v.floor().min(n.saturating_sub(2) as f64) as usize };
    let x0 = lo(x, g.nx);
    let y0 = lo(y, g.ny);
    let z0 = lo(z, g.nz);
    let fx = (x - x0 as f64) as f32;
    let fy = (y - y0 as f64) as f32;
    let fz = (z - z0 as f64) as f32;
    let x1 = (x0 + 1).min(g.nx - 1);
    let y1 = (y0 + 1).min(g.ny - 1);
    let z1 = (z0 + 1).min(g.nz - 1);
    let b00 = (x0 * g.ny + y0) * g.nz;
    let b01 = (x0 * g.ny + y1) * g.nz;
    let b10 = (x1 * g.ny + y0) * g.nz;
    let b11 = (x1 * g.ny + y1) * g.nz;
    let lerp = |a: f32, b: f32, f: f32| a + (b - a) * f;
    let c00 = lerp(flat[b00 + z0], flat[b00 + z1], fz);
    let c01 = lerp(flat[b01 + z0], flat[b01 + z1], fz);
    let c10 = lerp(flat[b10 + z0], flat[b10 + z1], fz);
    let c11 = lerp(flat[b11 + z0], flat[b11 + z1], fz);
    lerp(lerp(c00, c01, fy), lerp(c10, c11, fy), fx)
}

#[inline]
fn sample_f(cfg: &Cfg, flat: &[f32], pos: &[f64; 3]) -> f32 {
    if cfg.linear {
        sample_linear(flat, cfg.grid, pos)
    } else {
        flat[nearest_idx(cfg.grid, pos)]
    }
}

/// np.interp(x, xp, fp, left=0, right=0)
fn interp(x: f64, xp: &[f64], fp: &[f64]) -> f64 {
    let n = xp.len();
    if x < xp[0] || x > xp[n - 1] {
        return 0.0;
    }
    if x == xp[n - 1] {
        return fp[n - 1];
    }
    // last j with xp[j] <= x
    let mut j = 0usize;
    for k in 0..n - 1 {
        if xp[k] <= x {
            j = k;
        }
    }
    let slope = (fp[j + 1] - fp[j]) / (xp[j + 1] - xp[j]);
    slope * (x - xp[j]) + fp[j]
}

/// Gradient of the indicator of `lab` (Sobel-weighted 3x3x2 neighborhood) at the nearest voxel.
fn normals(flat: &[i32], g: Grid, pos: &[f64; 3], lab: i32) -> [f32; 3] {
    let dims = [g.nx, g.ny, g.nz];
    let mut idx = [0usize; 3];
    for a in 0..3 {
        idx[a] = (pos[a] + 0.5).floor().max(0.0).min((dims[a] - 1) as f64) as usize;
    }
    let clip = |v: isize, a: usize| -> usize { v.max(0).min(dims[a] as isize - 1) as usize };
    let mut grad = [0f32; 3];
    for ax in 0..3 {
        let others: Vec<usize> = (0..3).filter(|a| *a != ax).collect();
        let (o1, o2) = (others[0], others[1]);
        for b in -1isize..=1 {
            for c in -1isize..=1 {
                let w = ((2 - b.abs()) * (2 - c.abs())) as f32;
                for sgn in [1isize, -1isize] {
                    let mut cur = idx;
                    cur[ax] = clip(idx[ax] as isize + sgn, ax);
                    cur[o1] = clip(idx[o1] as isize + b, o1);
                    cur[o2] = clip(idx[o2] as isize + c, o2);
                    if flat[(cur[0] * g.ny + cur[1]) * g.nz + cur[2]] == lab {
                        grad[ax] += sgn as f32 * w;
                    }
                }
            }
        }
    }
    grad
}

fn shade(cfg: &Cfg, l: &Layer, pos: &[f64; 3], id: i32) -> ([f32; 3], f32) {
    let gr = normals(&l.flat_i, cfg.grid, pos, id);
    let n = [-(gr[0] / cfg.spacing32[0]), -(gr[1] / cfg.spacing32[1]), -(gr[2] / cfg.spacing32[2])];
    let mut nv = [0f32; 3];
    for i in 0..3 {
        nv[i] = n[0] * cfg.rot32[i][0] + n[1] * cfg.rot32[i][1] + n[2] * cfg.rot32[i][2];
    }
    let ln = (nv[0] * nv[0] + nv[1] * nv[1] + nv[2] * nv[2]).sqrt();
    if ln < 1e-6 {
        nv = [0.0, 0.0, -1.0];
    } else {
        nv = [nv[0] / ln, nv[1] / ln, nv[2] / ln];
    }
    if nv[2] > 0.0 {
        nv = [-nv[0], -nv[1], -nv[2]];
    }
    let lam = (nv[0] * cfg.light[0] + nv[1] * cfg.light[1] + nv[2] * cfg.light[2]).max(0.0).min(1.0);
    let k = cfg.ambient + (1.0 - cfg.ambient) * lam;
    let c = id as usize * 3;
    let rgb = [l.colors[c] * k, l.colors[c + 1] * k, l.colors[c + 2] * k];
    (rgb, nv[2].abs())
}

#[inline]
fn add(acc_c: &mut [f32; 3], acc_a: &mut f32, rgb: [f32; 3], a: f32) {
    let w = (1.0 - *acc_a) * a;
    acc_c[0] += w * rgb[0];
    acc_c[1] += w * rgb[1];
    acc_c[2] += w * rgb[2];
    *acc_a += w;
}

#[inline]
fn lut_rgb(l: &Layer, x: f32) -> [f32; 3] {
    let i = (x * 255.0) as usize;
    [l.lut[i * 3], l.lut[i * 3 + 1], l.lut[i * 3 + 2]]
}

#[inline]
fn norm_index(l: &Layer, v: f32) -> f32 {
    ((v - l.vmin) / l.span).max(0.0).min(1.0)
}

fn render_pixel(cfg: &Cfg, layers: &[Layer], u: f64, v: f64) -> [f32; 4] {
    let g = cfg.grid;
    let mut origin = [0f64; 3];
    let mut dvox = [0f64; 3];
    for k in 0..3 {
        origin[k] = cfg.center[k] + (u * cfg.rot[0][k] + v * cfg.rot[1][k]) / cfg.spacing[k];
        dvox[k] = cfg.rot[2][k] / cfg.spacing[k];
    }
    let dims = [g.nx as f64, g.ny as f64, g.nz as f64];
    let mut t0 = f64::NEG_INFINITY;
    let mut t1e = f64::INFINITY;
    for k in 0..3 {
        let lo = -0.5;
        let hi = dims[k] - 0.5;
        let (tin, tout);
        if dvox[k].abs() < 1e-12 {
            let inside = origin[k] >= lo && origin[k] <= hi;
            if inside {
                tin = f64::NEG_INFINITY;
                tout = f64::INFINITY;
            } else {
                tin = f64::INFINITY;
                tout = f64::NEG_INFINITY;
            }
        } else {
            let a = (lo - origin[k]) / dvox[k];
            let b = (hi - origin[k]) / dvox[k];
            tin = a.min(b);
            tout = a.max(b);
        }
        t0 = t0.max(tin);
        t1e = t1e.min(tout);
    }
    if !(t1e > t0) {
        return [0.0; 4];
    }
    let nsteps = (((t1e - t0) / cfg.step).ceil() as i64).max(1);
    let pos_at = |s: i64| -> [f64; 3] {
        let t = t0 + (s as f64 + 0.5) * cfg.step;
        [origin[0] + t * dvox[0], origin[1] + t * dvox[1], origin[2] + t * dvox[2]]
    };
    // MIP pre-pass.
    let mut mips: Vec<(f32, i64, [f32; 3])> = Vec::with_capacity(layers.len());
    for l in layers {
        if l.mode != MIP {
            mips.push((0.0, -1, [0.0; 3]));
            continue;
        }
        let mut mval = f32::NEG_INFINITY;
        let mut mstep = -1i64;
        for s in 0..nsteps {
            let val = sample_f(cfg, &l.flat_f, &pos_at(s));
            if val > mval {
                mval = val;
                mstep = s;
            }
        }
        let shown = mval.is_finite() && mval > l.vmin;
        if !shown {
            mips.push((mval, -1, [0.0; 3]));
        } else {
            mips.push((mval, mstep, lut_rgb(l, norm_index(l, mval))));
        }
    }
    let mut state = vec![0i32; layers.len()];
    let mut acc_c = [0f32; 3];
    let mut acc_a = 0f32;
    for s in 0..nsteps {
        if !(acc_a < cfg.early_stop) {
            break;
        }
        let pos = pos_at(s);
        for (li, l) in layers.iter().enumerate() {
            match l.mode {
                MIP => {
                    if mips[li].1 == s {
                        add(&mut acc_c, &mut acc_a, mips[li].2, l.opacity as f32);
                    }
                }
                COMPOSITE => {
                    let val = sample_f(cfg, &l.flat_f, &pos);
                    let x = ((val - l.vmin) / l.span).max(0.0).min(1.0);
                    let a0 = interp(x as f64, &l.tf_x, &l.tf_a) * l.opacity;
                    if a0 > 1e-4 {
                        let a1 = (1.0 - (1.0 - a0.max(0.0).min(1.0)).powf(cfg.wstep / cfg.reference)) as f32;
                        add(&mut acc_c, &mut acc_a, lut_rgb(l, x), a1);
                    }
                }
                SURFACE => {
                    let lab = l.flat_i[nearest_idx(g, &pos)];
                    let prev = state[li];
                    state[li] = lab;
                    if lab == prev {
                        continue;
                    }
                    let passes: &[bool] = if l.glass { &[true, false] } else { &[true] };
                    for &inward in passes {
                        let id = if inward { lab } else { prev };
                        if !l.sel[id as usize] {
                            continue;
                        }
                        let (rgb, nz) = shade(cfg, l, &pos, id);
                        let a = if l.glass {
                            let ga = l.glass_alpha;
                            let nzf = nz as f64;
                            (l.opacity * (ga + (1.0 - ga) * (1.0 - nzf) * (1.0 - nzf))).max(0.0).min(1.0) as f32
                        } else {
                            l.opacity as f32
                        };
                        add(&mut acc_c, &mut acc_a, rgb, a);
                    }
                }
                _ => {}
            }
        }
    }
    [acc_c[0], acc_c[1], acc_c[2], acc_a]
}

fn arr1_f32(t: &Bound<'_, PyTuple>, i: usize) -> PyResult<Vec<f32>> {
    let a: PyReadonlyArray1<f32> = t.get_item(i)?.extract()?;
    Ok(a.as_array().iter().copied().collect())
}

fn arr1_f64(t: &Bound<'_, PyTuple>, i: usize) -> PyResult<Vec<f64>> {
    let a: PyReadonlyArray1<f64> = t.get_item(i)?.extract()?;
    Ok(a.as_array().iter().copied().collect())
}

fn parse_layer(t: &Bound<'_, PyTuple>) -> PyResult<Layer> {
    // (mode, opacity, flat_f32, flat_i32, vmin, span, tf_x, tf_a, lut(256,3) f32, sel bool, colors(n,3) f32,
    //  glass, glass_alpha)
    let mode: u8 = t.get_item(0)?.extract()?;
    let opacity: f64 = t.get_item(1)?.extract()?;
    let flat_f = arr1_f32(t, 2)?;
    let fi: PyReadonlyArray1<i32> = t.get_item(3)?.extract()?;
    let flat_i: Vec<i32> = fi.as_array().iter().copied().collect();
    let vmin: f64 = t.get_item(4)?.extract()?;
    let span: f64 = t.get_item(5)?.extract()?;
    let tf_x = arr1_f64(t, 6)?;
    let tf_a = arr1_f64(t, 7)?;
    let lut2: PyReadonlyArray2<f32> = t.get_item(8)?.extract()?;
    let lut: Vec<f32> = lut2.as_array().iter().copied().collect();
    let sel1: PyReadonlyArray1<bool> = t.get_item(9)?.extract()?;
    let sel: Vec<bool> = sel1.as_array().iter().copied().collect();
    let col2: PyReadonlyArray2<f32> = t.get_item(10)?.extract()?;
    let colors: Vec<f32> = col2.as_array().iter().copied().collect();
    let glass: bool = t.get_item(11)?.extract()?;
    let glass_alpha: f64 = t.get_item(12)?.extract()?;
    if lut.len() != 256 * 3 {
        return Err(pyo3::exceptions::PyValueError::new_err("lut: expected shape (256, 3)"));
    }
    if mode == COMPOSITE || mode == MIP {
        if tf_x.len() < 2 || tf_x.len() != tf_a.len() {
            return Err(pyo3::exceptions::PyValueError::new_err("tf: expected two matching arrays of >= 2 points"));
        }
    }
    Ok(Layer { mode, opacity, flat_f, flat_i, vmin: vmin as f32, span: span as f32, tf_x, tf_a, lut, sel, colors, glass, glass_alpha })
}

/// March every ray; returns an `(width * height, 4)` float32 array: accumulated RGB (0..255 scale,
/// premultiplied by coverage) and accumulated alpha (0..1), the numpy path's `acc_c` and `acc_a`.
#[pyfunction]
#[pyo3(signature = (shape, cols, rows, rot, spacing, center, step, linear, light, ambient, early_stop, reference, wstep, layers))]
#[allow(clippy::too_many_arguments)]
fn march<'py>(
    py: Python<'py>,
    shape: (usize, usize, usize),
    cols: PyReadonlyArray1<f64>,
    rows: PyReadonlyArray1<f64>,
    rot: PyReadonlyArray1<f64>,
    spacing: PyReadonlyArray1<f64>,
    center: PyReadonlyArray1<f64>,
    step: f64,
    linear: bool,
    light: PyReadonlyArray1<f32>,
    ambient: f32,
    early_stop: f32,
    reference: f64,
    wstep: f64,
    layers: Vec<Bound<'py, PyTuple>>,
) -> PyResult<Bound<'py, PyArray2<f32>>> {
    let grid = Grid { nx: shape.0, ny: shape.1, nz: shape.2 };
    if grid.nx == 0 || grid.ny == 0 || grid.nz == 0 {
        return Err(pyo3::exceptions::PyValueError::new_err("shape: expected a non-empty volume"));
    }
    let cols: Vec<f64> = cols.as_array().iter().copied().collect();
    let rows: Vec<f64> = rows.as_array().iter().copied().collect();
    let r: Vec<f64> = rot.as_array().iter().copied().collect();
    let sp: Vec<f64> = spacing.as_array().iter().copied().collect();
    let ce: Vec<f64> = center.as_array().iter().copied().collect();
    let li: Vec<f32> = light.as_array().iter().copied().collect();
    if r.len() != 9 || sp.len() != 3 || ce.len() != 3 || li.len() != 3 {
        return Err(pyo3::exceptions::PyValueError::new_err("rot, spacing, center and light: unexpected lengths"));
    }
    let mut parsed = Vec::with_capacity(layers.len());
    for t in &layers {
        parsed.push(parse_layer(t)?);
    }
    let mut rot_m = [[0f64; 3]; 3];
    let mut rot32 = [[0f32; 3]; 3];
    for i in 0..3 {
        for j in 0..3 {
            rot_m[i][j] = r[i * 3 + j];
            rot32[i][j] = r[i * 3 + j] as f32;
        }
    }
    let cfg = Cfg {
        grid,
        linear,
        step,
        spacing: [sp[0], sp[1], sp[2]],
        spacing32: [sp[0] as f32, sp[1] as f32, sp[2] as f32],
        rot: rot_m,
        rot32,
        center: [ce[0], ce[1], ce[2]],
        light: [li[0], li[1], li[2]],
        ambient,
        early_stop,
        reference,
        wstep,
    };
    let (w, h) = (cols.len(), rows.len());
    let out = py.allow_threads(|| {
        let mut buf = vec![0f32; w * h * 4];
        buf.par_chunks_mut(4).enumerate().for_each(|(i, px)| {
            let res = render_pixel(&cfg, &parsed, cols[i % w], rows[i / w]);
            px.copy_from_slice(&res);
        });
        buf
    });
    let arr = Array2::from_shape_vec((w * h, 4), out)
        .map_err(|e| pyo3::exceptions::PyValueError::new_err(e.to_string()))?;
    Ok(arr.into_pyarray_bound(py))
}

#[pyfunction]
fn version() -> &'static str {
    env!("CARGO_PKG_VERSION")
}

/// One file inside the package, imported as `brkraw_viewer._accel`.
#[pymodule]
fn _accel(m: &Bound<'_, PyModule>) -> PyResult<()> {
    fit::register(m)?;
    m.add_function(wrap_pyfunction!(march, m)?)?;
    m.add_function(wrap_pyfunction!(version, m)?)?;
    m.add("__version__", "0.6.1rc3")?;
    Ok(())
}
