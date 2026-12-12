"""Server side of the tracker (web app, bot, cron tasks)."""

import os

# Shared hosting limits the number of processes/threads: keep numpy's BLAS single-threaded.
for _var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS"):
    os.environ.setdefault(_var, "1")
