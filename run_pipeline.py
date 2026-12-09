"""Run every data/ML step in order, skipping anything that is already cached.

Usage:
    python run_pipeline.py                      # everything
    python run_pipeline.py --skip sentiment rag # leave out slow steps
    python run_pipeline.py --only features forecast
    python run_pipeline.py --force transform    # rebuild one step
Steps: ingest, transform, features, forecast, sentiment, rag
"""

import argparse
import time
from collections.abc import Callable


def _ingest(force: bool) -> None:
    from src import ingest

    ingest.run()  # existing files are skipped


def _transform(force: bool) -> None:
    from src import transform

    transform.build_tables(force=force)


def _features(force: bool) -> None:
    from src import features

    features.build(force=force)


def _forecast(force: bool) -> None:
    from src import forecast

    forecast.train(force=force)


def _sentiment(force: bool) -> None:
    from src import sentiment

    sentiment.score_reviews(force=force)
    sentiment.product_sentiment(force=force)


def _rag(force: bool) -> None:
    from src import rag

    rag.build_index(force=force)


STEPS: dict[str, Callable[[bool], None]] = {
    "ingest": _ingest,
    "transform": _transform,
    "features": _features,
    "forecast": _forecast,
    "sentiment": _sentiment,
    "rag": _rag,
}


def main() -> None:
    """Parse arguments and run the selected steps in order."""
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--only", nargs="+", choices=STEPS, help="run just these steps")
    ap.add_argument("--skip", nargs="+", choices=STEPS, default=[], help="leave these steps out")
    ap.add_argument("--force", nargs="*", choices=[*STEPS, "all"], default=[], help="recompute these steps (or 'all')")
    args = ap.parse_args()

    selected = [s for s in (args.only or STEPS) if s not in args.skip]
    forced = set(STEPS) if "all" in args.force else set(args.force)
    t_all = time.time()
    for name in selected:
        print(f"\n=== {name} {'(forced)' if name in forced else ''}".rstrip() + " ===")
        t0 = time.time()
        STEPS[name](name in forced)
        print(f"--- {name} done in {time.time() - t0:.0f}s")
    from src import transform

    transform.create_views()  # make sure the DB sees newly created tables (e.g. product_sentiment)
    print(f"\nAll done in {(time.time() - t_all) / 60:.1f} min. Launch the app: streamlit run app/Home.py")


if __name__ == "__main__":
    main()
