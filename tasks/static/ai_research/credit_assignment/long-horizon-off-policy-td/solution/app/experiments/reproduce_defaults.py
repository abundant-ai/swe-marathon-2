"""Independent smoke reproduction of all default references on the public instances."""

from __future__ import annotations

import csv
import sys

from credit_lab import envs, runner
from credit_lab.references import REFERENCES, reference

from td_learner import make_learner


def main() -> None:
    output = csv.writer(sys.stdout)
    output.writerow(["public_instance", "method", "mean_excess", "final_excess", "status"])
    for instance in envs.public_instances():
        factories = [(name, reference(name)) for name in REFERENCES] + [("resolvent", make_learner)]
        for name, factory in factories:
            if name == "lstd" and instance.features.dim > 4096:
                output.writerow([instance.name, name, "", "", "inapplicable"])
                continue
            try:
                result = runner.run(instance, factory, "evaluation", 8_000, 101)
            except ArithmeticError as exc:
                output.writerow([instance.name, name, "", "", type(exc).__name__])
                continue
            output.writerow([instance.name, name, f"{result.area():.6g}", f"{result.metric[-1]:.6g}",
                             "diverged" if result.diverged else "ok"])


if __name__ == "__main__":
    main()
