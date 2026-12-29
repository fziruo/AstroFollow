# Import a local gravitational-wave sky map

Use a HEALPix localization as one update in a scene's `extensions.gw.maps` array. The importer reads a local file, converts pixel centers to right ascension and declination, and returns normalized probability mass. It does not select telescope pointings.

## Convert a file

From the source directory, install the optional packages once. The import itself runs offline. The simulator needs only the resulting JSON.

```sh
python -m pip install ".[skymap]"
python -m astrofollow skymap map.fits --map-id v1 --release-ms 0 -o runs/map.json
```

The extra installs NumPy ≥1.26, Astropy ≥7 and astropy-healpix ≥1.0. These packages load only when the importer runs. The equivalent Python call returns the same dictionary.

```python
from astrofollow.extensions.skymap import read_skymap

row = read_skymap("map.fits", map_id="v1", release_ms=0)
print(row["id"], len(row["pixels"]))
```

The map ID is 1–96 ASCII letters, digits, underscores or hyphens. Supply the release time as a nonnegative integer in milliseconds from the simulation epoch. It describes when the localization becomes available. The importer ignores FITS timestamps.

For a scenario with an existing pointing request named `FIELD_1`, the following attaches the map with a circular field radius of 2.5 degrees.

```python
scene.setdefault("extensions", {})["gw"] = {
    "pointings": {"FIELD_1": 2.5},
    "maps": [row],
}
```

Use unique map IDs and strictly increasing release times within the horizon. The first map must be available by the first associated pointing's release. To incorporate a revision, append a separately imported map to the same list. Pixel IDs are local to each map.

## Accepted FITS layouts

The importer follows [LIGO's FITS examples](https://lscsoft.docs.ligo.org/ligo.skymap/io/fits.html) and the [HEALPix FITS conventions](https://healpix.sourceforge.io/data/examples/healpix_fits_specs.pdf). Supply an empty primary HDU followed by one binary table with `PIXTYPE=HEALPIX` and `COORDSYS=C`. Coordinates are interpreted as ICRS. Galactic, ecliptic and explicitly different reference frames are rejected.

| ORDERING | Columns and indexing | Probability conversion |
| --- | --- | --- |
| `RING` or `NESTED` | Full-sky implicit `PROB`, scalar or fixed-length vector rows, exactly `12 × NSIDE²` values. NSIDE must be a power of two. | Each entry is a mass per pixel. The unit can be absent, dimensionless or `pix-1`. |
| `NUNIQ` | Explicit scalar integer `UNIQ` and scalar `PROBDENSITY`. Orders 0–29 may be mixed. | Density must have an inverse-solid-angle unit such as `sr-1` or `deg-2`. Multiply by pixel area before normalizing. |

`INDXSCHM`, if present, must agree with the layout. Probability columns use FITS floating-point formats E or D. Scaled, variable-length or null-marked probability fields are unsupported. Additional distance columns are ignored.

For [UNIQ encoding](https://docs.astropy.org/projects/astropy-healpix/en/latest/api/astropy_healpix.uniq_to_level_ipix.html), a cell at order $k$ with nested index $i$ has code $4\cdot4^k+i$ and area $\pi/(3\cdot4^k)$ steradians. At equal density an order-0 cell has four times the mass of an order-1 cell. A common density-unit factor cancels in normalization. Duplicate and ancestor–descendant overlaps are rejected even if one cell carries zero weight. Omitted regions in a partial multi-order map have zero weight. The resulting distribution is conditional on the supplied support.

## Interoperability check

The 0.4.0 importer was also checked locally with the [GW190425 public localization](https://gracedb.ligo.org/superevents/S190425z/view/), specifically [version 0 of the publication samples map](https://gracedb.ligo.org/api/v2/superevents/S190425z/files/GW190425_PublicationSamples.multiorder.fits,0). It returned 16,896 positive-mass cells, total probability 1.0. An independent calculation with Astropy HEALPix recovered the input nested index for every center. The comparison covered only the two-dimensional localization. The external file is not required by the tests or distributed with this package.

## Accuracy and limits

- Each positive-mass cell becomes a record such as `{"id":"R4","ra_deg":0.0,"dec_deg":0.0,"probability":0.75}` in the output `pixels` array, in file order. IDs use R or N plus the zero-based fixed index, or U plus UNIQ. Weights must be finite and nonnegative, with positive total mass. The importer normalizes even if the input sum differs from one.
- [Astropy HEALPix centers](https://docs.astropy.org/projects/astropy-healpix/en/latest/api/astropy_healpix.healpix_to_lonlat.html) represent whole cells. A pointing receives the entire mass of a cell whose center falls inside the field. Narrow fields or coarse maps can give large edge errors. Compare coverage at finer resolution before drawing quantitative conclusions.
- Use trusted local FITS or gzip-compressed FITS files up to 64 MiB both on disk and after decompression. At most 262,144 input cells are accepted, including zeros. This permits fixed maps through NSIDE 128. Large survey products require external preparation. The importer never downloads files or silently downsamples a map.
- Missing dependencies and unsupported maps raise `ValueError`. Run `python -m unittest discover -s tests -p "test_skymap.py" -v` to exercise the Python and command-line interfaces against temporary synthetic files.
