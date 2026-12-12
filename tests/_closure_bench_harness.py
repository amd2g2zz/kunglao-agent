# -*- coding: utf-8 -*-
"""tests/_closure_bench_harness.py — the closure-bench harness class.

Composes the experiment core with the assertion faces and owns the
end-to-end ``run`` (report written on every outcome).
"""
from __future__ import annotations

import time

from _closure_bench_assertions import AssertionMixin
from _closure_bench_core import ClosureBenchCore


class ClosureBench(AssertionMixin, ClosureBenchCore):
    def run(self) -> "ClosureBench":
        started = time.monotonic()
        try:
            self.run_core()
            self._a1()
            self._a2()
            self._a3()
            self._a4()
            self._a6()
            self._a7()
            self._a8()
            self._a9()
            self._a10()
            self._a11()
            self._a5_probe()
            self._a12()
            self._a13()
            self._a14()
        except Exception as exc:  # noqa: BLE001 — the report is the truth
            self.facts["fatal"] = f"{type(exc).__name__}: {exc}"
            for aid in [f"A{i}" for i in range(1, 15)]:
                if aid not in self.results:
                    self._result(aid, False,
                                 f"experiment aborted before this "
                                 f"assertion: {self.facts['fatal']}")
        finally:
            self.timings["wall"] = round(time.monotonic() - started, 2)
            self.write_report()
        return self
