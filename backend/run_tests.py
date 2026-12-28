"""Suite ordinaria offline, anche quando il codice assorbe un errore di rete.

Senza argomenti la suite intera gira in parallelo, un modulo alla volta per
processo (`--jobs N`, predefinito: i core disponibili; `--jobs 1` la esegue in
sequenza). Con dei nomi di test l'esecuzione è sequenziale e dettagliata, come
serve mentre si lavora su un singolo modulo.
"""

import argparse
import io
import os
import sys
import time
import unittest
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TESTS = ROOT / "backend/tests"

# La guardia del processo corrente: nel processo principale per l'esecuzione
# sequenziale, in ciascun processo di lavoro per quella parallela.
_guard = None


def _prepare() -> None:
    os.chdir(ROOT / "backend")
    for path in (ROOT / "tools/testing", TESTS):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))


def _result_class(guard):
    class OfflineResult(unittest.TextTestResult):
        def startTest(self, test):
            self.start_attempts = len(guard.attempts)
            super().startTest(test)

        def stopTest(self, test):
            attempts = guard.attempts[self.start_attempts :]
            if attempts:
                try:
                    raise AssertionError("\n".join(attempts))
                except AssertionError:
                    self.addFailure(test, sys.exc_info())
            super().stopTest(test)

    return OfflineResult


def _start_worker() -> None:
    global _guard
    _prepare()
    from offline import OfflineGuard

    # Resta attiva per tutta la vita del processo: e' il processo a essere
    # isolato, non il singolo modulo.
    _guard = OfflineGuard().__enter__()


def _run_module(name: str) -> dict:
    stream = io.StringIO()
    started = time.perf_counter()
    suite = unittest.TestLoader().loadTestsFromName(name)
    result = unittest.TextTestRunner(
        stream=stream, verbosity=1, resultclass=_result_class(_guard)
    ).run(suite)
    return {
        "name": name,
        "run": result.testsRun,
        "skipped": len(result.skipped),
        "ok": result.wasSuccessful(),
        "seconds": time.perf_counter() - started,
        "output": stream.getvalue(),
        "attempts": list(_guard.attempts),
    }


def _run_parallel(jobs: int) -> int:
    # I moduli piu' grandi per primi: sono i piu' lunghi, e partendo dopo
    # allungherebbero la coda quando gli altri processi sono gia' fermi.
    # Dividere per classe non accorcia: le classi piu' lente durano quanto i
    # loro moduli.
    modules = sorted(
        TESTS.glob("test_*.py"), key=lambda p: p.stat().st_size, reverse=True
    )
    started = time.perf_counter()
    results = []
    with ProcessPoolExecutor(max_workers=jobs, initializer=_start_worker) as pool:
        futures = [pool.submit(_run_module, module.stem) for module in modules]
        for future in as_completed(futures):
            outcome = future.result()
            results.append(outcome)
            if not outcome["ok"]:
                print(
                    f"\n=== {outcome['name']}: FALLITO\n{outcome['output']}", flush=True
                )

    elapsed = time.perf_counter() - started
    run = sum(item["run"] for item in results)
    skipped = sum(item["skipped"] for item in results)
    failed = [item["name"] for item in results if not item["ok"]]
    attempts = sorted({attempt for item in results for attempt in item["attempts"]})
    print(
        f"\nRan {run} tests in {elapsed:.1f}s ({len(results)} moduli, {jobs} processi)"
    )
    slowest = sorted(results, key=lambda item: item["seconds"], reverse=True)[:5]
    print(
        "Moduli piu' lenti: "
        + ", ".join(f"{i['name']} {i['seconds']:.1f}s" for i in slowest)
    )
    print(
        f"FAILED: {', '.join(sorted(failed))}" if failed else f"OK (skipped={skipped})"
    )
    print(f"Tentativi di rete esterna: {len(attempts)}")
    return 0 if not failed and not attempts else 1


def _run_sequential(names: list[str]) -> int:
    _prepare()
    from offline import OfflineGuard

    with OfflineGuard() as guard:
        loader = unittest.TestLoader()
        suite = loader.loadTestsFromNames(names) if names else loader.discover("tests")
        result = unittest.TextTestRunner(
            verbosity=2, resultclass=_result_class(guard)
        ).run(suite)
        print(f"Tentativi di rete esterna: {len(guard.attempts)}")
        return 0 if result.wasSuccessful() and not guard.attempts else 1


def main() -> int:
    if os.getenv("BORSA_ITALIANA_LIVE") == "1":
        raise SystemExit(
            "BORSA_ITALIANA_LIVE non ammesso nel runner offline: usare il comando live documentato."
        )
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "names", nargs="*", help="moduli o test da eseguire (es. test_fx)"
    )
    parser.add_argument("--jobs", type=int, default=None, help="processi in parallelo")
    args = parser.parse_args()
    jobs = args.jobs or (1 if args.names else os.cpu_count() or 1)
    if args.names or jobs == 1:
        return _run_sequential(args.names)
    return _run_parallel(jobs)


if __name__ == "__main__":
    raise SystemExit(main())
