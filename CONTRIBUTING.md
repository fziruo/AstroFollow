# Contributing to AstroFollow

Use a fresh source tree and Python 3.11 or later. Include a minimal synthetic reproduction with a bug report. Remove private catalogs, operational mission data, credentials, solver source and unpublished decision traces before sharing.

## Local checks

~~~sh
python -S -W error -m unittest discover -v
python -S -m astrofollow benchmark benchmarks/v1
python -X utf8 demo.py --lang en
~~~

For geometry development use Python 3.11 with `python -m pip install --upgrade -r requirements-orbit.txt` to refresh the local time tables. To exercise FITS imports, also run `python -m pip install -c requirements-orbit.txt "astropy-healpix>=1.0"`. Run `python -W error -m unittest discover -v` without `-S` and check the output for unintended skips. The [CI workflow](.github/workflows/ci.yml) includes core, orbit and distribution jobs. It has read-only repository permissions and no deployment steps.

## Changes to execution or data

- Keep choices at the controller boundary. New physical rules need both an execution check and a reconstruction test. Cover boundary times, zero availability, concurrent commitments and online information visibility where applicable.
- Treat the prepared scenes in `benchmarks/v1` as frozen inputs. Explain changes to the clock, action space or metrics. Use a new benchmark directory and a new manifest for incompatible revisions.
- Document units, conventions, dependency versions and the provenance of new samples. Include references and any required notices for third-party material.

## Packaging

From a clean tree, install `build`, then run `python -m build`. Inspect the source archive, wheel metadata, license and examples. Install the wheel into a clean environment and run `python -m astrofollow --version` from outside the checkout. Verify the benchmark with its absolute path. The wheel contains the library and console entry point. The source archive contains documentation, examples, frozen inputs and tests.

Report the scenario fingerprint, engine version and controller version with results. The bundled traces exercise integration and make no performance claims.
