"""The parsed Python files of one scan and the names of their modules."""

from collections.abc import Mapping

from sma.contracts import SkippedFile

from .pysource import PySource, Unreadable

_ROOTS = ("", "src/", "lib/")


class Project:
    def __init__(self, files: Mapping[str, bytes]) -> None:
        self.sources: dict[str, PySource] = {}
        self.skipped: list[SkippedFile] = []
        for path, data in sorted(files.items()):
            try:
                self.sources[path] = PySource(path, data)
            except Unreadable as error:
                self.skipped.append(SkippedFile(path=path, code=error.code, detail=error.detail))
        self._folders = {path.rpartition("/")[0] for path in files if path.endswith("/__init__.py")}

    def module(self, name: str, importer: str) -> PySource | None:
        """The local file that `import name` reads in `importer`, if there is one."""
        relative = name.replace(".", "/")
        folder = importer.rpartition("/")[0]
        roots = list(_ROOTS)
        if folder and folder not in self._folders:
            roots.append(folder + "/")
        for root in roots:
            for ending in (".py", "/__init__.py"):
                source = self.sources.get(f"{root}{relative}{ending}")
                if source is not None and source.path != importer:
                    return source
        return None
