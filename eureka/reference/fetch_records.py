"""Download the no-account design records and write them to data/ as `time,acc_g` CSV files.

These are three of the seven horizontal pairs for SNI 1726:2019 Pasal 12.3.3 (El Centro NS is already in
data/). The other four pairs (Landers 1992, Tohoku 2011, Tokachi-oki 2003, Geiyo 2001) need a PEER or
NIED account and are not fetched here. Nothing is scaled: scaling waits on the design site and site class.

  El Centro 1940, EW    vibrationdata.com/elcentro_EW.dat (time s, acc g; same source as elcentro_NS.csv)
  Maule 2010 Mw 8.8     USGS NSMP corrected zip 20100227_0634, station CCSP (San Pedro de la Paz,
                        Colegio Concepcion, 109 km), horizontal channels at 7 and 97 deg
  Nisqually 2001 Mw 6.8 USGS NSMP corrected zip 20010228_1, station 2101 (Olympia, WDOT Highway Test
                        Lab, 18 km), horizontal channels at 180 and 270 deg

USGS SMC files (format: escweb.wr.usgs.gov/nsmp-data/docs/smcfmt.txt) hold corrected acceleration in
cm/s^2; they are converted to g with g = 980.665 cm/s^2. A manifest (data/records_manifest.csv) lists
each output file with its source, station, azimuth, dt, length, PGA and SHA-256.

Usage (from eureka/, needs numpy only):
  .venv/bin/python reference/fetch_records.py                 download and convert into data/
  .venv/bin/python reference/fetch_records.py --from-dir DIR  use files already downloaded into DIR
                                                              (elcentro_EW.dat and the two *_corr.zip)
  .venv/bin/python reference/fetch_records.py --list ZIP      list every SMC record in a zip and stop
"""
import argparse, csv, hashlib, io, pathlib, sys, urllib.request, zipfile
import numpy as np

ROOT = pathlib.Path(__file__).resolve().parent.parent
G_CM = 980.665
INT_NULL = -32768

ELCENTRO_EW_URL = "https://www.vibrationdata.com/elcentro_EW.dat"
USGS = "https://ca.water.usgs.gov/nsmp/{e}/zips/{e}_corr.zip"

# event id, output prefix, station match (text code or station number), expected horizontal PGA by azimuth
# (cm/s^2, USGS preliminary corrected peaks tables; used only as a warning check)
EVENTS = [
    dict(event="20100227_0634", prefix="maule2010", station="CCSP", expect={7: 638.0, 97: 594.0}),
    dict(event="20010228_1", prefix="nisqually2001", station="2101", expect={180: 217.7, 270: 250.1}),
]


# ---------------------------------------------------------------- SMC reader
def _num(s):
    s = s.strip()
    if not s:
        return None
    try:
        return float(s)
    except ValueError:                       # Fortran may drop the E: "1.2345-1"
        for i in range(len(s) - 1, 0, -1):
            if s[i] in "+-" and s[i - 1] not in "eE":
                return float(s[:i] + "E" + s[i:])
        raise


def _fields(lines, width):
    out = []
    for ln in lines:
        ln = ln.rstrip("\r\n")
        out += [ln[i:i + width] for i in range(0, len(ln), width)]
    return out


def read_smc(text):
    """Parse one USGS SMC file. Returns dict or None if the text is not SMC."""
    lines = text.splitlines()
    if len(lines) < 27 or not lines[0][:1].strip().isdigit():
        return None
    ints = [int(f) if f.strip() else INT_NULL for f in _fields(lines[11:17], 10)][:48]
    reals = [_num(f) for f in _fields(lines[17:27], 15)][:50]
    if len(ints) < 48 or len(reals) < 50:
        return None
    n_comment, n_values = ints[15], ints[16]
    data_lines = lines[27 + n_comment:]
    vals = [v for v in (_num(f) for f in _fields(data_lines, 10)) if v is not None][:n_values]
    if len(vals) != n_values:
        raise ValueError(f"expected {n_values} values, read {len(vals)}")
    rate = reals[1]
    vals = np.asarray(vals, float)
    if rate is None or rate <= 0 or rate > 1e30:          # unevenly sampled: time, value pairs
        t, a = vals[0::2], vals[1::2]
    else:
        t, a = np.arange(n_values) / rate, vals
    return dict(
        dtype=int(lines[0][:1]), dtype_text=lines[0].strip(),
        code=lines[2][:4].strip(), channel=lines[2][4:5].strip(),
        station_no=ints[29], azimuth=None if ints[13] == INT_NULL else ints[13],
        vertical=None if ints[12] == INT_NULL else ints[12],
        rate=rate, n=len(a), t=t - t[0], a_cm=a, line6=lines[5].rstrip(), line7=lines[6].rstrip(),
    )


def smc_records(zbytes):
    """Yield (name, record) for every SMC file in a zip (one level of nested zips is opened too)."""
    with zipfile.ZipFile(io.BytesIO(zbytes)) as z:
        for name in sorted(z.namelist()):
            if name.endswith("/"):
                continue
            raw = z.read(name)
            if name.lower().endswith(".zip"):
                for sub, rec in smc_records(raw):
                    yield f"{name}/{sub}", rec
                continue
            try:
                rec = read_smc(raw.decode("latin-1"))
            except Exception as exc:                     # a damaged file should not stop the others
                print(f"  skip {name}: {exc}", file=sys.stderr)
                continue
            if rec:
                yield name, rec


# ---------------------------------------------------------------- output
def write_csv(path, t, a_g, dt_digits):
    with open(path, "w", newline="") as f:
        f.write("time_s,acc_g\n")
        for ti, ai in zip(t, a_g):
            f.write(f"{ti:.{dt_digits}f},{ai:.7f}\n")


def sha256(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def fetch(url, src_dir, name):
    if src_dir:
        p = pathlib.Path(src_dir) / name
        if not p.exists():
            sys.exit(f"{p} not found (download {url} there, or run without --from-dir)")
        return p.read_bytes()
    print(f"downloading {url}")
    req = urllib.request.Request(url, headers={"User-Agent": "fps-records-fetch/1.0"})
    with urllib.request.urlopen(req, timeout=300) as r:
        return r.read()


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--from-dir", help="folder holding elcentro_EW.dat and the *_corr.zip files")
    ap.add_argument("--out", default=str(ROOT / "data"), help="output folder (default eureka/data)")
    ap.add_argument("--list", metavar="ZIP", help="list the SMC records in ZIP and exit")
    args = ap.parse_args()

    if args.list:
        for name, r in smc_records(pathlib.Path(args.list).read_bytes()):
            pk = np.abs(r["a_cm"]).max()
            print(f"{name}: type {r['dtype']} code={r['code']!r} sta_no={r['station_no']} az={r['azimuth']} "
                  f"vert={r['vertical']} rate={r['rate']} n={r['n']} peak={pk:.2f}")
        return

    out = pathlib.Path(args.out); out.mkdir(parents=True, exist_ok=True)
    manifest, warnings = [], []

    # El Centro EW: two columns, time (s) and acceleration (g)
    raw = fetch(ELCENTRO_EW_URL, args.from_dir, "elcentro_EW.dat").decode("latin-1")
    rows = []
    for ln in raw.splitlines():
        p = ln.replace(",", " ").split()
        if len(p) >= 2:
            try:
                rows.append((float(p[0]), float(p[1])))
            except ValueError:
                pass
    d = np.array(rows)
    if len(d) < 100 or np.any(np.diff(d[:, 0]) <= 0):
        sys.exit("elcentro_EW.dat: could not read a strictly increasing time column")
    path = out / "elcentro_EW.csv"
    with open(path, "w", newline="") as f:          # same layout as elcentro_NS.csv
        for ti, ai in d:
            f.write(f"{ti:.2f},{ai:.6f}\n")
    manifest.append(dict(file=path.name, event="1940 Imperial Valley (El Centro)", source=ELCENTRO_EW_URL,
                         station="El Centro, Imperial Valley Irrigation District", azimuth_deg="EW (90)",
                         dt_s=round(float(np.median(np.diff(d[:, 0]))), 6), length_s=round(float(d[-1, 0] - d[0, 0]), 4),
                         n=len(d), pga_g=round(float(np.abs(d[:, 1]).max()), 6)))

    for ev in EVENTS:
        url = USGS.format(e=ev["event"])
        zb = fetch(url, args.from_dir, f"{ev['event']}_corr.zip")
        found = {}
        for name, r in smc_records(zb):
            if r["dtype"] != 2 or r["azimuth"] is None:
                continue                                  # corrected horizontal acceleration only
            if ev["station"] not in (r["code"], str(r["station_no"])):
                continue
            az = r["azimuth"] % 360
            if az in found:
                warnings.append(f"{ev['prefix']}: several files at azimuth {az}; kept {found[az][0]}")
                continue
            found[az] = (name, r)
        if len(found) != 2:
            sys.exit(f"{ev['prefix']}: expected 2 horizontal channels for station {ev['station']}, found "
                     f"{sorted(found)}. Run --list on the zip to see what it holds.")
        for az, (name, r) in sorted(found.items()):
            a_g = r["a_cm"] / G_CM
            dt = float(np.median(np.diff(r["t"])))
            digits = max(2, len(f"{dt:.6f}".rstrip("0").split(".")[1]))
            path = out / f"{ev['prefix']}_{ev['station']}_{az:03d}.csv"
            write_csv(path, r["t"], a_g, digits)
            pk_cm = float(np.abs(r["a_cm"]).max())
            exp = ev["expect"].get(az)
            if exp and abs(pk_cm - abs(exp)) / abs(exp) > 0.10:
                warnings.append(f"{path.name}: peak {pk_cm:.1f} cm/s2 vs {abs(exp):.1f} in the USGS peaks table")
            manifest.append(dict(file=path.name, event=ev["prefix"], source=f"{url} :: {name}",
                                 station=" ".join(x for x in (r["code"], "" if r["station_no"] == INT_NULL else
                                                  str(r["station_no"]), r["line6"][10:40].strip()) if x),
                                 azimuth_deg=az, dt_s=round(dt, 6), length_s=round(float(r["t"][-1]), 4),
                                 n=r["n"], pga_g=round(pk_cm / G_CM, 6)))

    for m in manifest:
        m["sha256"] = sha256(out / m["file"])
    with open(out / "records_manifest.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(manifest[0]))
        w.writeheader(); w.writerows(manifest)
    for m in manifest:
        print(f"{m['file']:<32} dt {m['dt_s']:.4f} s  {m['length_s']:7.2f} s  PGA {m['pga_g']:.4f} g")
    for wmsg in warnings:
        print("WARNING:", wmsg, file=sys.stderr)


if __name__ == "__main__":
    main()
