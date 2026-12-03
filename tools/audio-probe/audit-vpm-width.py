"""Report which columns in the LX04 diagnostic dump actually carry varying values."""
import argparse
from pathlib import Path

import numpy as np


def summarize(directory):
    tables = sorted(path for path in directory.glob("ams_*.txt") if path.stat().st_size)
    if not tables:
        raise ValueError(f"{directory}: no acoustic score files")
    data = np.concatenate([np.loadtxt(path, dtype=np.int32, ndmin=2) for path in tables])
    varying = np.flatnonzero(data.min(axis=0) != data.max(axis=0))
    padding = np.flatnonzero(np.all(data == -2000, axis=0))
    print(f"{directory}: files={len(tables)} frames={len(data)} width={data.shape[1]}")
    print(f"varying={len(varying)} last_varying={varying[-1] if len(varying) else '-'}")
    print(f"all_minus_2000={len(padding)} first={padding[0] if len(padding) else '-'}")
    print(f"tail_from_64_all_minus_2000={data.shape[1] > 64 and np.all(data[:, 64:] == -2000)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directories", type=Path, nargs="+")
    for directory in parser.parse_args().directories:
        summarize(directory)
