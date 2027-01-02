//! Array kernels for core.fit. All arrays are C-order crops. Reductions use
//! fixed blocks in index order so the Rayon pool size cannot move a boundary.
use numpy::ndarray::Array3;
use numpy::{IntoPyArray, PyArray3, PyReadonlyArray1, PyReadonlyArray3};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use rayon::prelude::*;

pub fn register(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(fit_distance, m)?)?;
    m.add_function(wrap_pyfunction!(fit_blur, m)?)?;
    m.add_function(wrap_pyfunction!(fit_mask, m)?)?;
    Ok(())
}

type Triple = (f64, f64, f64);

fn dimensions<T: numpy::Element>(input: &PyReadonlyArray3<'_, T>) -> PyResult<[usize; 3]> {
    let (x, y, z) = input.as_array().dim();
    if x == 0 || y == 0 || z == 0 {
        return Err(PyValueError::new_err("Expected a nonempty box"));
    }
    Ok([x, y, z])
}

fn spacing(h: Triple) -> PyResult<[f64; 3]> {
    let steps = [h.0, h.1, h.2];
    if steps.iter().any(|v| !v.is_finite() || *v <= 0.0) {
        return Err(PyValueError::new_err("Expected positive voxel sizes"));
    }
    Ok(steps)
}

fn volume<'py, T: numpy::Element>(
    py: Python<'py>,
    shape: [usize; 3],
    values: Vec<T>,
) -> PyResult<Bound<'py, PyArray3<T>>> {
    let array = Array3::from_shape_vec(shape, values)
        .map_err(|e| PyValueError::new_err(e.to_string()))?;
    Ok(array.into_pyarray_bound(py))
}

#[derive(Clone, Copy)]
struct Site<L> {
    distance: f64,
    label: L,
}

// Each pass moves the leading dimension to the end. After three passes
// the original layout is restored, including for a single slice.
fn transform<L: Copy + Send + Sync>(
    seeds: &[bool],
    shape: [usize; 3],
    steps: [f64; 3],
    label: impl Fn(usize) -> L + Sync,
) -> Vec<Site<L>> {
    let empty = Site { distance: f64::INFINITY, label: label(0) };
    let mut source: Vec<_> = seeds.par_iter().enumerate().map(|(i, &on)| {
        if on { Site { distance: 0.0, label: label(i) } } else { empty }
    }).collect();
    let mut target = vec![empty; source.len()];
    for (n, step) in shape.into_iter().zip(steps) {
        let stride = source.len() / n;
        target.par_chunks_mut(n).enumerate().for_each_init(
            || Vec::<(usize, f64)>::with_capacity(n),
            |stack, (line, output)| {
                stack.clear();
                let at = |p: usize| source[line + p * stride];
                for q in 0..n {
                    let d = at(q).distance;
                    if !d.is_finite() {
                        continue;
                    }
                    let mut start = f64::NEG_INFINITY;
                    while let Some(&(p, prev)) = stack.last() {
                        let cross = (d - at(p).distance) / (2.0 * step * step * (q - p) as f64)
                            + (q + p) as f64 * 0.5;
                        if cross > prev {
                            start = cross;
                            break;
                        }
                        stack.pop();
                    }
                    stack.push((q, start));
                }
                if stack.is_empty() {
                    output.fill(empty);
                    return;
                }
                let mut level = 0;
                for (q, item) in output.iter_mut().enumerate() {
                    while level + 1 < stack.len() && stack[level + 1].1 < q as f64 {
                        level += 1;
                    }
                    let p = stack[level].0;
                    *item = at(p);
                    let delta = (q as f64 - p as f64) * step;
                    item.distance += delta * delta;
                }
            },
        );
        std::mem::swap(&mut source, &mut target);
    }
    source
}

type Distances<'py> = (Bound<'py, PyArray3<f64>>, Option<Bound<'py, PyArray3<usize>>>);

#[pyfunction]
fn fit_distance<'py>(
    py: Python<'py>,
    seeds: PyReadonlyArray3<bool>,
    voxel_size: Triple,
    nearest: bool,
) -> PyResult<Distances<'py>> {
    let shape = dimensions(&seeds)?;
    let steps = spacing(voxel_size)?;
    let input = seeds.as_slice()?;
    let (distance, labels) = py.allow_threads(|| {
        if nearest {
            let sites = transform(input, shape, steps, |i| i);
            let labels = sites.par_iter().map(|s| s.label).collect::<Vec<_>>();
            let distance = sites.par_iter().map(|s| s.distance).collect::<Vec<_>>();
            (distance, Some(labels))
        } else {
            // A zero-sized label halves the working set for the three band transforms.
            let sites = transform(input, shape, steps, |_| ());
            let distance = sites.into_par_iter().map(|s| s.distance).collect::<Vec<_>>();
            (distance, None)
        }
    });
    Ok((volume(py, shape, distance)?, labels.map(|v| volume(py, shape, v)).transpose()?))
}

#[pyfunction]
fn fit_blur<'py>(
    py: Python<'py>,
    values: PyReadonlyArray3<f64>,
    sigmas: Triple,
) -> PyResult<Bound<'py, PyArray3<f64>>> {
    let shape = dimensions(&values)?;
    let sigmas = spacing(sigmas)?;
    let mut source = values.as_slice()?.to_vec();
    let out = py.allow_threads(move || {
        let mut target = vec![0.0; source.len()];
        for (axis, sigma) in sigmas.into_iter().enumerate() {
            let n = shape[axis];
            let radius = (4.0 * sigma + 0.5) as usize;
            if n == 1 || radius == 0 {
                continue;
            }
            let stride: usize = shape[axis + 1..].iter().product();
            let mut weights: Vec<_> = (0..=radius).map(|i| {
                let x = i as f64 / sigma;
                (-0.5 * x * x).exp()
            }).collect();
            let total = weights[0] + 2.0 * weights[1..].iter().sum::<f64>();
            for w in &mut weights {
                *w /= total;
            }
            // Precompute mirror offsets once per coordinate, shared by all lines.
            let reflect = |i: isize| {
                let p = i.rem_euclid(2 * n as isize) as usize;
                p.min(2 * n - 1 - p) * stride
            };
            let taps: Vec<_> = (0..n).map(|i| {
                (1..=radius).map(|k| {
                    (reflect(i as isize - k as isize), reflect((i + k) as isize), weights[k])
                }).collect::<Vec<_>>()
            }).collect();
            target.par_chunks_mut(8192).enumerate().for_each(|(block, chunk)| {
                for (offset, dest) in chunk.iter_mut().enumerate() {
                    let i = block * 8192 + offset;
                    let pos = (i / stride) % n;
                    let base = i - pos * stride;
                    let mut sum = source[i] * weights[0];
                    for &(lo, hi, weight) in &taps[pos] {
                        sum += (source[base + lo] + source[base + hi]) * weight;
                    }
                    *dest = sum;
                }
            });
            std::mem::swap(&mut source, &mut target);
        }
        source
    });
    volume(py, shape, out)
}

const FIXED: u32 = u32::MAX;
const BLOCK: usize = 4096;

struct Row {
    neighbors: [u32; 6],
    weights: [f64; 6],
    diagonal: f64,
    rhs: f64,
}

impl Row {
    fn apply(&self, x: &[f64], i: usize) -> f64 {
        let mut y = self.diagonal * x[i];
        for k in 0..6 {
            let j = self.neighbors[k];
            if j != FIXED {
                y -= self.weights[k] * x[j as usize];
            }
        }
        y
    }
}

fn dot(a: &[f64], b: &[f64]) -> f64 {
    a.par_chunks(BLOCK).zip(b.par_chunks(BLOCK))
        .map(|(x, y)| x.iter().zip(y).map(|(u, v)| u * v).sum::<f64>())
        .collect::<Vec<_>>().into_iter().sum()
}

fn cg(rows: &[Row], mut x: Vec<f64>) -> Vec<f64> {
    let rhs: Vec<_> = rows.iter().map(|row| row.rhs).collect();
    let tolerance = 1e-6 * dot(&rhs, &rhs);
    let mut residual: Vec<_> = rows.par_iter().enumerate()
        .map(|(i, row)| row.rhs - row.apply(&x, i)).collect();
    let mut z: Vec<_> = rows.iter().zip(&residual).map(|(row, r)| r / row.diagonal).collect();
    let mut search = z.clone();
    let mut applied = vec![0.0; rows.len()];
    let mut rho = dot(&residual, &z);
    for _ in 0..500 {
        if dot(&residual, &residual) <= tolerance {
            break;
        }
        applied.par_iter_mut().enumerate().for_each(|(i, y)| {
            *y = rows[i].apply(&search, i);
        });
        let alpha = rho / dot(&search, &applied);
        x.par_iter_mut().zip(residual.par_iter_mut()).zip(z.par_iter_mut())
            .enumerate().for_each(|(i, ((value, r), preconditioned))| {
                *value += alpha * search[i];
                *r -= alpha * applied[i];
                *preconditioned = *r / rows[i].diagonal;
            });
        let next = dot(&residual, &z);
        let beta = next / rho;
        search.par_iter_mut().zip(&z).for_each(|(p, v)| *p = v + beta * *p);
        rho = next;
    }
    x
}

struct Band<'a> {
    shape: [usize; 3],
    steps: [f64; 3],
    image: &'a [f64],
    mask: &'a [bool],
    core: &'a [bool],
    free: &'a [bool],
    chance: &'a [f64],
}

impl Band<'_> {
    fn solve(&self, smoothness: f64) -> Vec<bool> {
        let mut ids = vec![FIXED; self.mask.len()];
        let mut points = Vec::with_capacity(self.chance.len());
        for (i, &unknown) in self.free.iter().enumerate() {
            if unknown {
                ids[i] = points.len() as u32;
                points.push(i);
            }
        }
        let strides = [self.shape[1] * self.shape[2], self.shape[2], 1];
        let mut sum = [0.0; 3];
        let mut counts = [0usize; 3];
        // Count an incident face only once, including those facing fixed seeds.
        for &i in &points {
            for axis in 0..3 {
                let stride = strides[axis];
                let pos = (i / stride) % self.shape[axis];
                if pos > 0 && !self.free[i - stride] {
                    sum[axis] += (self.image[i] - self.image[i - stride]).powi(2);
                    counts[axis] += 1;
                }
                if pos + 1 < self.shape[axis] {
                    sum[axis] += (self.image[i] - self.image[i + stride]).powi(2);
                    counts[axis] += 1;
                }
            }
        }
        let axes = counts.iter().filter(|&&n| n != 0).count();
        if axes == 0 {
            return self.mask.to_vec();
        }
        let variance = (sum.iter().zip(counts).filter(|&(_, n)| n > 0)
            .map(|(s, n)| s / n as f64).sum::<f64>() / axes as f64).max(1e-12);
        let minimum = self.steps.into_iter().fold(f64::INFINITY, f64::min);
        let scales = self.steps.map(|h| (minimum / h).powi(2));
        let mut rows: Vec<Row> = points.par_iter().map(|&i| {
            let mut row = Row {
                neighbors: [FIXED; 6],
                weights: [0.0; 6],
                diagonal: 0.0,
                rhs: 0.0,
            };
            for axis in 0..3 {
                let stride = strides[axis];
                let pos = (i / stride) % self.shape[axis];
                for side in 0..2 {
                    let j = match side {
                        0 if pos > 0 => i - stride,
                        1 if pos + 1 < self.shape[axis] => i + stride,
                        _ => continue,
                    };
                    let delta = self.image[i] - self.image[j];
                    let weight = ((-delta * delta / variance).exp() + 1e-4) * scales[axis];
                    row.diagonal += weight;
                    if self.core[j] {
                        row.rhs += weight;
                    }
                    row.neighbors[axis * 2 + side] = ids[j];
                    row.weights[axis * 2 + side] = weight;
                }
            }
            row
        }).collect();

        let mut degrees: Vec<_> = rows.iter().map(|r| r.diagonal).collect();
        let half = degrees.len() / 2;
        let (left, mid, _) = degrees.select_nth_unstable_by(half, |a, b| a.total_cmp(b));
        let median = if points.len() % 2 == 0 {
            (*mid + left.iter().copied().fold(0.0, f64::max)) * 0.5
        } else {
            *mid
        };
        let penalty = median / smoothness;
        let drawn: Vec<_> = points.iter().map(|&i| if self.mask[i] { 1.0 } else { 0.0 }).collect();
        for (i, row) in rows.iter_mut().enumerate() {
            row.diagonal += 0.11 * penalty;
            row.rhs += penalty * (0.01 * drawn[i] + 0.1 * self.chance[i]);
        }
        let probability = cg(&rows, drawn);
        let mut result = self.core.to_vec();
        for (&i, p) in points.iter().zip(probability) {
            result[i] = p > 0.5;
        }
        result
    }
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
fn fit_mask<'py>(
    py: Python<'py>,
    image: PyReadonlyArray3<f64>,
    mask: PyReadonlyArray3<bool>,
    core: PyReadonlyArray3<bool>,
    free: PyReadonlyArray3<bool>,
    voxel_size: Triple,
    chance: PyReadonlyArray1<f64>,
    smoothness: f64,
) -> PyResult<Bound<'py, PyArray3<bool>>> {
    let shape = dimensions(&image)?;
    if dimensions(&mask)? != shape || dimensions(&core)? != shape || dimensions(&free)? != shape {
        return Err(PyValueError::new_err("Expected matching boxes"));
    }
    let band = Band {
        shape,
        steps: spacing(voxel_size)?,
        image: image.as_slice()?,
        mask: mask.as_slice()?,
        core: core.as_slice()?,
        free: free.as_slice()?,
        chance: chance.as_slice()?,
    };
    let n = band.chance.len();
    if n == 0 || n >= FIXED as usize || band.free.iter().filter(|&&v| v).count() != n {
        return Err(PyValueError::new_err("Expected one probability per free voxel"));
    }
    volume(py, shape, py.allow_threads(|| band.solve(smoothness)))
}
