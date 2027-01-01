# Solver/runner container for the real-sample unit.
# The sample artifact is mounted read-only at /work at run time; the
# generator source and the goldens (unit-spec.yaml) are never mounted:
# the container sees the artifact and the solver tool only.
FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1
COPY solver/solve.py /solver/solve.py
WORKDIR /work
