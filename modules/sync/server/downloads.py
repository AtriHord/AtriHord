"""The download queue, as the two jobs see it: `downloads.queue` and `downloads.tasks`, which the downloads module
provides, asked for at each use."""


class QueueError(Exception):
    """The queue cannot say, or did not take a link: wait, and ask again later."""


class Queue:
    def __init__(self, get):
        self._get = get             # core.get

    def tasks(self):
        """The pixiv downloads. "I do not know" is never an empty list: a job takes a missing task as finished."""
        ask = self._get("downloads.tasks")
        tasks = ask("pixiv") if ask else None
        if tasks is None:
            raise QueueError("it has not read its tasks yet" if ask else "the downloads module is not running")
        return tasks

    def submit(self, url):
        """Queue one link -> the task's id. ValueError of the queue: a link it refuses. RuntimeError or None: later."""
        put = self._get("downloads.queue")
        if put is None:
            raise QueueError("the downloads module is not running")
        try:
            queued = put(url)
        except ValueError as exc:
            raise QueueError(f"refused: {exc}")
        except RuntimeError as exc:
            raise QueueError(str(exc) or "later")
        if not queued or not queued[0]:
            raise QueueError("later")
        return queued[0]
