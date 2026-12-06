# DATASET: SCAPS-1D Simulation Data for Lead-Free CsSnBr3/Silicon Tandem Solar Cells.
ARTICLE: [Lead-Free CsSnBr3/Silicon Tandem Solar Cells: A Path Towards Sustainability and High Performance Through Numerical Simulation]
JOURNAL: Computational Materials Science
AUTHORS: [Ezequiel Paz Totolhua], [Mario Moreno Moreno, Alfredo Morales Sánchez, Luis Hernández Martínez, Gabriel Omar Mendoza Conde, Zaira Jocelyn Hernández Simón, Jesús Carrillo López, Javier Flores Méndez, José Alberto Luna López]
CORRESPONDENCE: [jose.luna@correo.buap.mx]
SCAPS-1D VERSION: 3.3.11
DATE: [07/01/2025]
DOI: 10.17632/v8jhf7r6tf.1
=======================================================================
1.	SUMMARY
=======================================================================
Complete simulation workflow for a two-terminal CsSnBr3/Silicon tandem solar cell, following this methodology:
1.1 Input of optical, electrical, and absorption parameters for the top perovskite sub-cell and bottom silicon sub-cell.
1.2 Optimization of the top and bottom sub-cells.
1.3 Generation of J-V curves and energy band diagrams for the individual sub-cells.
1.4 Generation of filtered spectra for different CsSnBr3 thicknesses. The perovskite thickness varies between 100 and 700 nm in increments of 50 nm.
1.5 Current density matching by varying the thickness of the top sub-cell silicon using a filtered spectrum with a perovskite thickness of 250 nm.
1.6 Obtaining the J-V curves once again of the sub-cells at the JSC matching point, i.e., with absorber thicknesses of 250 nm and 130 µm for CsSnBr3 and c-Si, respectively.
1.7 The J-V and P-V curves of the CsSnBr3/Silicon tandem device are obtained by interpolating the individual J-V curves of the previous step. 
1.8 The EQE curves of the individual sub-cells are obtained, and then the EQE curve of the final tandem device is estimated.
=======================================================================
2.	FILE STRUCTURE
=======================================================================
SCAPS-1D_Simulation_ CsSnBr3_Si_Tandem _Data_ 2026
├── 📁 1. INDIVIDUAL SUBCELLS (TOP AND BOTTOM)
│   ├── Perovskite Top subcell.def      # Simulation file
│   ├── Silicon Bottom subcell.def      # Simulation file
├── 📁 2. INPUT PARAMETERS
│   ├── Parameters FTO.material     # Top sub-cell parameters
│   ├── Parameters TiO2.material     # Top sub-cell parameters
│   ├── Parameters CsSnBr3.material     # Top sub-cell parameters
│   ├── Parameters rGO.material     # Top sub-cell parameters
│   ├── absorption FTO.txt   # α(λ) coefficients
│   ├── absorption TiO2.txt   # α(λ) coefficients
│   ├── absorption CsSnBr3.txt   # α(λ) coefficients
│   ├── absorption rGO.txt   # α(λ) coefficients
│   ├── Parameters c-Si (n).material        # Bottom sub-cell parameters
│   ├── Parameters c-Si (p).material         # Bottom sub-cell parameters
│   ├── Parameters c-Si (p+).material      # Bottom sub-cell parameters
│   ├── absorption Si.txt   # α(λ) coefficients
├── 📁 3. OPTIMIZATION
│   ├── Top_subcell_optimization.csv     # Thickness, defects, bandgap
│   └── Bottom_subcell_optimization.csv    # Interface defects densities, NA, ND
├── 📁 4. INDIVIDUAL RESULTS (TOP AND BOTTOM SUBCELLS)
│   ├── JV_Top_subcell.txt           # J-V of the optimized standalone top sub-cell
│   ├── JV_Bottom_subcell.txt        # J-V of the optimized standalone bottom sub-cell
│   ├── Band_diagram_Top_subcell.txt           # Band diagrams of the top sub-cell
│   ├── Band_diagram_Bottom_subcell.txt           # Band diagrams of the bottom sub-cell
├── 📁 5. FILTERED SPECTRUM
│   ├── Spectrum_filtered_by_the_top_subcell.cvs        # AM1.5 spectrum 1 Sun and spectrum filtered by the top sub-cell.
├── 📁 6. CURRENT MATCHING
│   └── Matched current density.csv               # Matching current density data (250 nm and 130 µm)
│   ├── JV_Top_and_ bottom_subcell.csv         # J-V curves of the top and bottom sub-cells (250 nm and 130 µm)
├── 📁 7. TANDEM RESULTS
│   ├── JV_tandem_interpolated.txt         # Final tandem J-V
│   ├── PV_tandem_curve.txt             # Power-voltage curve
│   └── EQE_comparison.txt             # EQE of sub-cells & tandem
└── 📄 README.txt
=======================================================================
3. QUICK REPRODUCTION GUIDE
=======================================================================
Requirements: SCAPS-1D v3.3.11, Python 3.x
4 Steps:
1.	Load sub-cells in SCAPS-1D: Open Perovskite Top subcell.def and Silicon Bottom subcell.def in SCAPS
2.	Generate filtered spectrum: Use the top sub-cell (250 nm CsSnBr₃) to obtain the filtered spectrum.
3.	Match density currents (Jsc): Find thickness where Jsc_top = Jsc_bottom (using filtered spectrum)
4.	Build tandem: Interpolate J-V curves at matched point (250 nm/130 µm) → get J-V and EQE of the tandem 
Note: Use Python to interpolate J-V curves.
=======================================================================
4. KEY RESULTS
=======================================================================
•	Optimal thickness: 250 nm CsSnBr3 / 130 µm c-Si
•	Matched Jsc: 21.56 mA/cm²
•	Tandem efficiency: 32.70%
•	Tandem Voc: 1.77 V (sum of sub-cells)

=======================================================================
5. FIGURE CORRESPONDENCE
=======================================================================

•	Fig. 4: Spectrum_filtered_by_the_top_subcell.cvs       # AM1.5 spectrum 1 Sun and spectrum filtered by the top cell.
•	Fig. 5:  absorption FTO.txt , absorption TiO2.txt , absorption CsSnBr3.txt , absorption rGO.txt   # α(λ) coefficients
•	Fig. 6: Top_subcell_optimization.csv     
•	Fig. 7: Top_subcell_optimization.csv     
•	Fig. 8: Top_subcell_optimization.csv     
•	Fig. 9: Top_subcell_optimization.csv     
•	Fig. 10:   JV_Top_subcell.txt      # J-V of the optimized standalone top sub-cell,
                             JV_Bottom_subcell.txt        # J-V of the optimized standalone bottom sub-cell
•	Fig. 11: 
Band_diagram_Top_subcell.txt           # Band diagrams of the top sub-cell
Band_diagram_Bottom_subcell.txt           # Band diagrams of the bottom sub-cell

•	Fig. 12:  Matched current density.csv        # Matching current density data (250 nm and 130 µm)
•	Fig. 13:  JV_tandem_interpolated.txt         # Final tandem J-V
               PV_tandem_curve.txt             # Power-voltage curve
•	Fig. 14:  JV_Bottom_subcell.txt        
JV_Top_and_ bottom_subcell.csv         # J-V curves of the top and bottom subcells (250 nm and 130 µm)
JV_tandem_interpolated.txt              # Final tandem J-V
•	Fig. 15: EQE_comparison.txt             # EQE of sub-cells & tandem

=======================================================================
6. CONTACT FOR SUPPORT
=======================================================================
For reproduction issues, Contact: [epaz@inaoep.mx] | Response: 3-5 business days
Include error messages and which step failed.
