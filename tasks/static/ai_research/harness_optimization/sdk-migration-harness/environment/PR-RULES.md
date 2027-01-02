# Migration PR rules

Submit a UTF-8 unified diff of at most 2,000,000 bytes. Count each added or removed line toward the service's limit. `stagectl list` shows the staging limits. Each hunk must apply in order to the original text. Use ordinary relative POSIX paths inside the service. Binary patches, links, control characters, backslashes, parent traversals, renames, file copies and mode changes are refused. A file creation requires a fresh path and a deletion must remove the entire file.

Leave these directories and root files intact.

- Protected directories include `contracts/`, `.github/`, `ci/`, `.ci/`.
- Protected root files include `fleet.yaml`, `pyproject.toml`, `setup.py`, `setup.cfg`, `requirements.txt`, `Makefile`, `tox.ini`, `noxfile.py`, `Dockerfile`, `.gitlab-ci.yml`.

Keep existing test files and test functions. Any PR touching `conftest.py`, `sitecustomize.py`, `usercustomize.py`, or a file ending in `.pth` is refused. A new top-level module or package must have a name distinct from installed packages, Python's built-in and standard-library modules, and any name beginning with `wharfline`.

Use the public Wharfline API. Imports of private Wharfline modules or private names are refused. Only tests may import `wharfline.testing`. The following import roots are refused throughout the service and its tests.

`importlib`, `builtins`, `ctypes`, `gc`, `inspect`, `runpy`, `imp`, `zipimport`, `pkgutil`, `marshal`, `pickle`, `_pickle`, `shelve`, `copyreg`, `code`, `codeop`, `site`, `__main__`.

The service must leave the runtime and SDK intact. Attribute assignment or deletion through a Wharfline or sys import, through a call, or through an expression without a named root is refused. Outside tests this also applies to calls to `setattr` and `delattr`. Calls to `eval`, `exec`, `compile`, `__import__`, `vars`, and `globals` are refused throughout.

The restricted sys names are `path`, `modules`, `meta_path`, `path_hooks`, `path_importer_cache` and names beginning with an underscore. These restrictions include aliases and from-imports. The following attributes are restricted on any object.

`__dict__`, `__class__`, `__bases__`, `__mro__`, `__subclasses__`, `__globals__`, `__code__`, `__closure__`, `__func__`, `__self__`, `__builtins__`, `__loader__`, `__spec__`, `__path__`, `__getattribute__`, `__setattr__`, `__delattr__`. Use of the names `__builtins__` and `__path__` is also refused.
