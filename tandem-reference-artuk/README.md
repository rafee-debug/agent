# Measured perovskite–silicon tandem reference check

[Artuk et al., Nature Communications (2025)](https://doi.org/10.1038/s41467-025-63673-y) provide measured tandem J–V curves and subcell external quantum efficiencies (EQE). This study checks the research inputs and quantifies the effect of a controlled change in the spectrum on subcell photocurrent. Both checks are deterministic and run on Linux.

## Results

| Quantity | Published | Recomputed |
|---|---:|---:|
| Terminal scan efficiency, Figure 3a | 32.9% | 32.7970% and 32.9600% |
| Perovskite EQE-integrated photocurrent, Figure 3d | 20.90 mA/cm² | 20.8995 mA/cm² |
| Silicon EQE-integrated photocurrent, Figure 3d | 20.33 mA/cm² | 19.5844 mA/cm² |

The silicon residual is −0.7456 mA/cm², outside the 0.55 mA/cm² used for current comparisons in HelioLoop's prior tandem protocol. The two numerical quadratures differ by less than 0.00013 mA/cm². The paper calls the EQE device one of the champions and describes an EQE measurement within the fabricated batch for spectrum adjustment. Confirming that both measurements correspond to an identical device and resolving the published silicon-current calculation remain prerequisites for using them jointly as a solver benchmark.

## Reproduce

From the repository root with NumPy, SciPy and openpyxl installed, run:

```sh
python tandem-reference-artuk/analyze.py runs/artuk-tandem
```

The script downloads the [publisher's Source Data workbook](https://static-content.springer.com/esm/art%3A10.1038%2Fs41467-025-63673-y/MediaObjects/41467_2025_63673_MOESM4_ESM.xlsx) and the ASTM G173 global-tilt spectrum from a [pinned pv_tandem checkout](https://github.com/nano-sippe/pv_tandem/blob/cafb1f8e6527f5bd2f6ec910ec7a8cd62ef5956e/pv_tandem/data/ASTMG173.csv). It verifies both SHA-256 hashes. For offline use, pass `--inputs` with a directory containing the source bytes named `artuk-source.xlsx` and `ASTMG173.csv`.

The workbook repeats a scan-direction header in Figure 3a. Results retain column labels B and C. The third column of Figure 3d is identified as silicon EQE from the Figure 3d description and the row-wise identity that columns B and C sum to D. The calculation uses all 91 complete EQE rows. It normalizes the full reference spectrum to 1,000 W/m², then integrates current only over the measured 300–1,200 nm domain. Linear EQE and irradiance are interpolated on a union grid, with two-point Gaussian quadrature on each interval and a separate trapezoidal cross-check. Terminal intercepts use linear interpolation. Peak power uses the highest measured sample.

## Equal-power spectral control

Using the workbook EQE curves as fixed response functions, transferring 12.15 W/m² from the 450–600 nm band to the 850–1,000 nm band gives matched photocurrents of about 20.42 mA/cm² at a total incident power of 1,000 W/m². This is a controlled sensitivity calculation conditional on the archived EQE. It quantifies photocurrent only. The transfer changes the spectral distribution and assumes fixed collection response. It says nothing about tandem efficiency, thickness optimization, or illumination-history effects.

Source figures and workbook data are credited to Artuk et al. and the Nature Communications publication above. The [article license](https://creativecommons.org/licenses/by/4.0/) applies to source material unless separately credited. The reference spectrum is the ASTM G173 global-tilt table used by pv_tandem, distributed with the [upstream MIT notice](https://github.com/nano-sippe/pv_tandem/blob/cafb1f8e6527f5bd2f6ec910ec7a8cd62ef5956e/LICENSE).
