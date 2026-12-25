# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later


from .qt_compat import qt_deleted

_RETIRED_JOBS: set = set()


def retire_render_job(job) -> None:

    if qt_deleted(job) or job in _RETIRED_JOBS:
        return
    try:
        job.setParent(None)
    except RuntimeError:
        return
    _RETIRED_JOBS.add(job)

    def _done(j=job):
        _RETIRED_JOBS.discard(j)
        try:
            j.deleteLater()
        except RuntimeError:
            pass

    try:
        job.finished.disconnect()
    except (TypeError, RuntimeError):
        pass
    try:
        job.finished.connect(_done)
        if job.isActive():
            job.cancelWithoutBlocking()
        else:
            _done()
    except RuntimeError:
        _RETIRED_JOBS.discard(job)


def retire_all(jobs: list) -> None:
    while jobs:
        retire_render_job(jobs.pop())


def render_jobs_for(owner) -> list:

    jobs = []
    owner.destroyed.connect(lambda _obj=None: retire_all(jobs))
    return jobs
