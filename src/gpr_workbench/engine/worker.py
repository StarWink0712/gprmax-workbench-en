"""Only this subprocess imports the solver; each invocation runs one Case."""

import argparse
import json
import random
from pathlib import Path

from ..stdio import configure_utf8

def main():
    configure_utf8()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest")
    parser.add_argument("--case", type=int, default=1)
    args = parser.parse_args()
    path = Path(args.manifest).resolve()
    manifest = json.loads(path.read_text("utf-8"))
    import numpy as np
    import gprMax

    seed = manifest.get("random_seed")
    if seed is not None:
        random.seed(seed)
        np.random.seed(seed)
    kwargs = dict(manifest["run_kwargs"])
    total = kwargs.pop("n")
    # n counts Cases from i, not an upper bound. One Case is the pause boundary.
    kwargs.update(n=1, i=args.case if total > 1 else None,
                  inputfile=str(path.parent / "model.in"),
                  outputfile=str(path.parent / (f"model{args.case}" if total > 1 else "model")),
                  show_progress_bars=True)
    print(f"WORKBENCH_CASE {args.case}/{total}", flush=True)
    gprMax.run(**kwargs)
    print(f"WORKBENCH_CASE_DONE {args.case}/{total}", flush=True)


if __name__ == "__main__":
    main()
