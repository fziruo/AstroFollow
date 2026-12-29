# Attribution and provenance

The AstroFollow project files and synthetic examples carry the [MIT license](LICENSE), copyright 2026 fziruo. The license covers the work distributed here. Separately installed packages retain their own terms.

## Background

The earlier research workflow drew on the visibility and spacecraft modeling ideas of [M4OPT](https://github.com/m4opt/m4opt/tree/61a1497e5623dc30dff5211cd9ffd6a729425691). Its [provenance record](https://github.com/m4opt/m4opt/blob/61a1497e5623dc30dff5211cd9ffd6a729425691/licenses/README.rst) acknowledges material from [NASA Dorado Scheduling](https://github.com/nasa/dorado-scheduling). We acknowledge both projects. AstroFollow implements a separate execution engine, rotation and geometry routines. This distribution includes no vendored M4OPT or Dorado modules, search code, sky grids or mission files.

## Optional dependencies

| Package | Purpose |
| --- | --- |
| [python-sgp4](https://pypi.org/project/sgp4/) | TLE construction, serialization and propagation using WGS72 |
| [Astropy](https://www.astropy.org/) and [PyERFA](https://pypi.org/project/pyerfa/) | Times, coordinate transformations, solar and lunar directions |
| [astropy-iers-data](https://pypi.org/project/astropy-iers-data/) | Locally installed Earth orientation and leap-second tables |
| [NumPy](https://numpy.org/) | Vector calculations and sampled masks |
| [astropy-healpix](https://astropy-healpix.readthedocs.io/) | Optional HEALPix center coordinates for the [FITS reader](docs/skymap.md) |

The standard library suffices for the core and all prepared benchmark replays. No third-party wheel, Earth orientation table or external catalog is bundled. Reference versions are recorded in [requirements-orbit.txt](requirements-orbit.txt) and prepared scenarios.

## Data

[Coverage 01](benchmarks/coverage-v1/README.md) uses invented targets, sample masses and visibility intervals. The [LIGO sky map FITS conventions](https://lscsoft.docs.ligo.org/ligo.skymap/io/fits.html) informed the optional import format. External sky maps retain their own provenance and terms. No external localization files are bundled.

All orbit lines in the examples are synthetic. The two-spacecraft fixture is reconstructed from its orbital elements in [the geometry tests](tests/test_geometry.py). [Follow-up 01](benchmarks/v1/README.md) uses a parameterized synthetic shell, virtual sites, illustrative alert populations, computed calendars and fixed action records. No historical observation, operational TLE, trained model or private research trace is required.
