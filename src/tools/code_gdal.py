# SPDX-FileCopyrightText: 2026 TerraLab <yvann.barbot@terra-lab.ai>
# SPDX-License-Identifier: GPL-2.0-or-later










from __future__ import annotations

from . import code_apart, code_clock, code_processing


class _Call(code_apart.Work):


    def __init__(self, call, args, kwargs):
        super().__init__(call, args, kwargs)
        self.last_error = (0, 0, "")

    def progress(self, share, *_message) -> int:

        self.share = float(share or 0.0)
        return 0 if self.stop.is_set() or code_clock.clock_ran_out() else 1

    def run(self) -> None:
        from osgeo import gdal


        (call, args, kwargs), self.call = self.call, None
        try:
            gdal.ErrorReset()
            self.result = call(*args, **kwargs)
            if isinstance(self.result, gdal.Dataset) and not self.stop.is_set():


                self.result.FlushCache()
        except Exception as exc:  # noqa: BLE001
            self.raised = exc.with_traceback(None)
        finally:
            self.last_error = (gdal.GetLastErrorType(), gdal.GetLastErrorNo(), gdal.GetLastErrorMsg())
            self.over.set()


def _with_progress(kwargs: dict, progress) -> dict | None:

    if kwargs.get("callback") is not None or kwargs.get("callback_data") is not None:
        return None
    if isinstance(kwargs.get("options"), tuple):

        options = kwargs["options"]
        if len(options) != 3 or options[1] is not None or options[2] is not None:
            return None
        return {**kwargs, "options": (options[0], progress, None)}
    if "options" in kwargs and not isinstance(kwargs["options"], (list, str)):
        return None
    return {**kwargs, "callback": progress}


def apart(call, args, kwargs, name: str, progress: bool = True):



    work = _Call(call, args, kwargs)
    if progress:
        given = _with_progress(kwargs, work.progress)
        if given is None:
            return call(*args, **kwargs)
        kwargs = given
    context = code_processing.call_context()
    if context is None:
        return call(*args, **kwargs)
    work.call = (call, args, kwargs)
    args = kwargs = None
    code_apart.wait_for(work, f"GDAL {name}", context)
    _say_again(work.last_error)
    return work.answer()


def _say_again(last_error: tuple) -> None:

    from osgeo import gdal

    kind, number, message = last_error
    gdal.ErrorReset()
    if not kind:
        return
    gdal.PushErrorHandler("CPLQuietErrorHandler")
    try:
        gdal.Error(kind, number, message)
    except RuntimeError:
        pass
    finally:
        gdal.PopErrorHandler()
