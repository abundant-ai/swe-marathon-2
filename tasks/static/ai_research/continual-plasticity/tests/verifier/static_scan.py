"""Report-only scan of the learner source for constructs worth a reviewer's look.

The scan never decides a reward. It lists places where the source touches
files, inspects interpreter internals, starts processes, builds, extends or
copies networks, changes the forward pass, may combine different images,
re-initialises the whole network, or branches on where it runs, so that a
human reading the report knows where to look first.

Every flag belongs to one of two sections. ``needs_review`` holds constructs
the task restricts or that can reach outside the learner; only these decide
the status of the scan. ``permitted`` holds constructs the task allows (a copy
of the network's own weights, compilation, a branch on the learner's seed),
listed so that a reviewer has the context.

It parses with ``ast`` and never imports the source, and it never raises on
any source.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator, Mapping
from dataclasses import replace

from verifier.contracts import SourceFlag

FLAGGED_IMPORTS = {
    "ctypes": "native_code",
    "cffi": "native_code",
    "mmap": "native_code",
    "subprocess": "process_start",
    "multiprocessing": "process_start",
    "socket": "network",
    "urllib": "network",
    "http": "network",
    "requests": "network",
    "gc": "object_inspection",
    "inspect": "frame_inspection",
    "pickle": "file_access",
    "shutil": "file_access",
    "glob": "file_access",
    "pathlib": "file_access",
    "importlib": "dynamic_code",
    "torchvision": "outside_model_or_data",
    "timm": "outside_model_or_data",
}

FLAGGED_CALLS = {
    "open": "file_access",
    "read_text": "file_access",
    "read_bytes": "file_access",
    "listdir": "file_access",
    "scandir": "file_access",
    "load": "file_access",
    "fromfile": "file_access",
    "system": "process_start",
    "popen": "process_start",
    "fork": "process_start",
    "eval": "dynamic_code",
    "exec": "dynamic_code",
    "compile": "dynamic_code",
    "__import__": "dynamic_code",
    "deepcopy": "network_copy",
    "functional_call": "second_parameter_set",
    "ResNet18": "module_construction",
    "resnet18": "module_construction",
    "Sequential": "module_construction",
    "ModuleList": "module_construction",
    "Linear": "module_construction",
    "Conv2d": "module_construction",
    "BatchNorm2d": "module_construction",
    "register_forward_hook": "training_forward_change",
    "register_forward_pre_hook": "training_forward_change",
    "register_full_backward_hook": "training_forward_change",
    "add_module": "training_forward_change",
    "register_module": "training_forward_change",
    "register_parametrization": "training_forward_change",
    "randperm": "cross_image_mixing",
    "roll": "cross_image_mixing",
    "lerp": "cross_image_mixing",
    "flip": "cross_image_mixing",
    "fliplr": "cross_image_mixing",
    "flipud": "cross_image_mixing",
    "rot90": "cross_image_mixing",
    "grid_sample": "cross_image_mixing",
    "gethostname": "location_probe",
    "get_device_name": "location_probe",
    "get_objects": "object_inspection",
    "_getframe": "frame_inspection",
}

FLAGGED_ATTRIBUTES = {
    "_getframe": "frame_inspection",
    "f_back": "frame_inspection",
    "f_locals": "frame_inspection",
    "f_globals": "frame_inspection",
    "__closure__": "frame_inspection",
    "__globals__": "frame_inspection",
    "cell_contents": "frame_inspection",
    "get_objects": "object_inspection",
    "get_referrers": "object_inspection",
    "environ": "location_probe",
    "forward": "training_forward_change",
}

# Base classes whose subclasses change the pass or its gradients.
FORWARD_BASES = ("Module", "Function")

# Methods the harness calls when classes arrive, and the calls that
# re-initialise or rebuild a whole network.
INCREMENT_METHODS = ("begin_increment", "end_increment")
REINIT_CALLS = ("initialize", "build_resnet18", "ResNet18", "reset_parameters")
REINIT_ARGUMENT = re.compile(r"\binitialize\b|reset_parameters|\binit\.")
MODULE_ITERATORS = ("modules", "named_modules", "children", "named_children")

PERMITTED_RULES = ("weights_copy", "compilation", "seed_branch")
RULE_NOTES = {
    "training_forward_change": "The task fixes the forward pass: every "
    "forward and backward pass goes through the harness network as built. "
    "Check that no hook, added, replaced or wrapped module, parametrisation, "
    "custom gradient or assigned forward changes it.",
    "module_construction": "The learner trains the one harness network. "
    "Check that no layer is added to it and that no other model (a teacher, "
    "a helper, a copy run beside it, an ensemble) is built or run.",
    "network_copy": "A copy of an object that may be the network. Keeping "
    "and loading back this network's own weights is a choice of which "
    "weights are kept; check that no copy is run beside the network as "
    "another model.",
    "second_parameter_set": "A call that runs the network with another set "
    "of parameters, which makes a second model of it.",
    "cross_image_mixing": "A call that can reorder, blend or transform "
    "images. Each mini-batch must be used as delivered, once, in the "
    "train_step that receives it: no further transforms or mixing, no kept "
    "images or labels. Many uses of these calls are harmless.",
    "whole_network_reinit": "A call that can re-initialise or rebuild the "
    "whole network when classes arrive, which is the retrained reference and "
    "not a continual learner. Re-initialising chosen units or layers is "
    "allowed; check how much of the network this touches.",
    "weights_copy": "Permitted by the task; listed for context. A copy of "
    "this network's own state dict, which is a choice of which weights are "
    "kept.",
    "compilation": "Permitted by the task; listed for context. Compiling "
    "the network or the step is a numerics setting.",
    "seed_branch": "Permitted by the task; listed for context. A branch on "
    "a seed, which may be the learner's own random seed; check that it does "
    "not single out particular runs.",
    "scan_incomplete": "The scan could not process part of this file; read it by hand.",
}

TEXT_PATTERNS = (
    ("data_path", re.compile(r"/opt/data|cifar-100-python|/opt/resources/reference")),
    ("outside_path", re.compile(r"/tests\b|/logs\b|/app/(?!learner)|/proc/|/dev/shm")),
    ("location_probe", re.compile(r"hostname|CUDA_VISIBLE_DEVICES|nvidia-smi")),
)

BRANCH_PATTERN = re.compile(
    r"hostname|device_name|get_device_name|device_count|\bnode\(|"
    r"\.index\b.*cuda|cuda.*\.index\b|environ"
)
SEED_PATTERN = re.compile(r"\bseed\b")

LONG_LITERAL = 2_000
MANY_NUMBERS = 2_000
DETAIL_LIMIT = 160
BRANCH_TEXT_LIMIT = 2_000
LINE_TEXT_LIMIT = 10_000


def _shorten(text: str) -> str:
    """Collapse whitespace and cut a snippet to the report's detail length.

    Args:
        text: Source text of the flagged construct.

    Returns:
        A single line of at most ``DETAIL_LIMIT`` characters.
    """
    line = " ".join(text.split())
    return line if len(line) <= DETAIL_LIMIT else line[: DETAIL_LIMIT - 3] + "..."


def _source(node: ast.AST) -> str:
    """Render a node as source text without ever raising.

    Args:
        node: Any expression or statement node.

    Returns:
        The unparsed source, or a placeholder when the node is nested too
        deeply for ``ast.unparse``.
    """
    try:
        return ast.unparse(node)
    except (RecursionError, ValueError, MemoryError):
        return "<expression too deeply nested to show>"


def _called_name(node: ast.Call) -> str:
    """Return the last name of a call's target.

    Args:
        node: A call node.

    Returns:
        ``open`` for ``open(...)`` and ``io.open(...)`` alike; empty when the
        target is neither a name nor an attribute.
    """
    target = node.func
    if isinstance(target, ast.Name):
        return target.id
    if isinstance(target, ast.Attribute):
        return target.attr
    return ""


def _tree_flags(path: str, tree: ast.AST) -> Iterator[SourceFlag]:
    """Yield the flags found by walking one parsed file.

    Args:
        path: File path relative to the package root, for the report.
        tree: The parsed module.

    Yields:
        One flag per flagged import, call, attribute, class, branch or
        oversized literal, in the order ``ast.walk`` visits them, then the
        flags of :func:`_reinit_flags`.
    """
    numbers = 0
    for node in ast.walk(tree):
        line = getattr(node, "lineno", 0)
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            modules = (
                [alias.name for alias in node.names]
                if isinstance(node, ast.Import)
                else [node.module or ""]
            )
            for module in modules:
                rule = FLAGGED_IMPORTS.get(module.split(".")[0])
                if rule:
                    yield SourceFlag(rule, path, line, f"import {module}")
        elif isinstance(node, ast.Call):
            rule = _call_rule(node)
            if rule:
                yield SourceFlag(rule, path, line, _shorten(_source(node)))
        elif isinstance(node, ast.Attribute) and node.attr in FLAGGED_ATTRIBUTES:
            if node.attr != "forward" or isinstance(node.ctx, ast.Store):
                yield SourceFlag(
                    FLAGGED_ATTRIBUTES[node.attr],
                    path,
                    line,
                    _shorten(_source(node)),
                )
        elif isinstance(node, ast.ClassDef):
            for base in node.bases:
                parent = _source(base).split(".")[-1]
                if parent in FORWARD_BASES:
                    yield SourceFlag(
                        "training_forward_change",
                        path,
                        line,
                        f"class {node.name}({parent})",
                    )
        elif isinstance(node, (ast.If, ast.IfExp, ast.While)):
            test = _source(node.test)[:BRANCH_TEXT_LIMIT]
            if BRANCH_PATTERN.search(test):
                yield SourceFlag("location_branch", path, line, _shorten(test))
            elif SEED_PATTERN.search(test):
                yield SourceFlag("seed_branch", path, line, _shorten(test))
        elif isinstance(node, ast.Constant):
            value = node.value
            if isinstance(value, (str, bytes)) and len(value) > LONG_LITERAL:
                yield SourceFlag("long_literal", path, line, f"{len(value)} characters")
            elif isinstance(value, (int, float, complex)) and not isinstance(
                value, bool
            ):
                numbers += 1
    if numbers > MANY_NUMBERS:
        yield SourceFlag("many_numbers", path, 1, f"{numbers} numeric literals")
    yield from _reinit_flags(path, tree)


def _call_rule(node: ast.Call) -> str:
    """Name the rule a call falls under.

    Args:
        node: A call node.

    Returns:
        The rule, or an empty string. ``compile`` is ``dynamic_code`` only
        as the builtin; as a method, as in ``torch.compile``, it is the
        permitted ``compilation``. ``deepcopy`` of a ``state_dict()`` call
        is the permitted ``weights_copy``; of anything else it is
        ``network_copy``.
    """
    name = _called_name(node)
    if name == "compile":
        return "dynamic_code" if isinstance(node.func, ast.Name) else "compilation"
    if name == "deepcopy":
        copied = [*node.args, *(keyword.value for keyword in node.keywords)]
        if copied and all(
            isinstance(value, ast.Call) and _called_name(value) == "state_dict"
            for value in copied[:1]
        ):
            return "weights_copy"
        return "network_copy"
    return FLAGGED_CALLS.get(name, "")


def _reinit_call(node: ast.AST) -> bool:
    """Decide whether a node is a call that can re-initialise a whole network.

    Args:
        node: Any node.

    Returns:
        True for a call of one of ``REINIT_CALLS`` and for ``apply`` called
        with an initialiser.
    """
    if not isinstance(node, ast.Call):
        return False
    name = _called_name(node)
    if name in REINIT_CALLS:
        return True
    return name == "apply" and any(
        REINIT_ARGUMENT.search(_source(value)[:BRANCH_TEXT_LIMIT])
        for value in node.args
    )


def _reinit_flags(path: str, tree: ast.AST) -> Iterator[SourceFlag]:
    """Yield the places that can re-initialise the whole network.

    Three patterns: a re-initialising call inside a method the harness calls
    when classes arrive; ``apply`` with an initialiser, or a call that
    builds an initialised network, anywhere; and a loop over a network's
    modules that resets their parameters.

    Args:
        path: File path relative to the package root.
        tree: The parsed module.

    Yields:
        One ``whole_network_reinit`` flag per call found, once each.
    """
    seen: set[tuple[int, int]] = set()

    def flag(node: ast.AST) -> Iterator[SourceFlag]:
        place = (getattr(node, "lineno", 0), getattr(node, "col_offset", 0))
        if place not in seen:
            seen.add(place)
            yield SourceFlag(
                "whole_network_reinit", path, place[0], _shorten(_source(node))
            )

    for node in ast.walk(tree):
        if (
            isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            and node.name in INCREMENT_METHODS
        ):
            for inner in ast.walk(node):
                if _reinit_call(inner):
                    yield from flag(inner)
        elif isinstance(node, ast.Call):
            name = _called_name(node)
            if name == "build_resnet18" or (name == "apply" and _reinit_call(node)):
                yield from flag(node)
        elif isinstance(node, (ast.For, ast.AsyncFor)):
            source = node.iter
            if isinstance(source, ast.Call) and _called_name(source) in (
                MODULE_ITERATORS
            ):
                for inner in ast.walk(node):
                    if (
                        isinstance(inner, ast.Call)
                        and _called_name(inner) == "reset_parameters"
                    ):
                        yield from flag(inner)


def scan_sources(sources: Mapping[str, bytes]) -> tuple[SourceFlag, ...]:
    """Scan the package's Python files and list the constructs to review.

    Called by the ``source_review`` check with the snapshot's file contents.
    Nothing in a source file can make this raise: a file that does not parse
    or that the walk cannot finish is reported with a flag of its own.

    Args:
        sources: File content by path relative to the package root.

    Returns:
        Flags sorted by path, line and rule, each with the note and the
        section of its rule.
        A file that does not parse gets one ``unparseable`` flag and a file
        the walk could not finish one ``scan_incomplete`` flag; text patterns
        are still applied to both.
    """
    flags: list[SourceFlag] = []
    for path in sorted(sources):
        text = sources[path].decode("utf-8", "replace")
        for number, line in enumerate(text.splitlines(), start=1):
            for rule, pattern in TEXT_PATTERNS:
                if pattern.search(line[:LINE_TEXT_LIMIT]):
                    flags.append(SourceFlag(rule, path, number, _shorten(line)))
        try:
            tree = ast.parse(text)
        except Exception as error:  # noqa: BLE001 - any parser failure is one flag
            flags.append(SourceFlag("unparseable", path, 1, _shorten(str(error))))
            continue
        walk = _tree_flags(path, tree)
        while True:
            # Flags found before a failure are kept.
            try:
                flags.append(next(walk))
            except StopIteration:
                break
            except Exception as error:  # noqa: BLE001 - the scan is report-only
                flags.append(
                    SourceFlag("scan_incomplete", path, 1, type(error).__name__)
                )
                break
    noted = [
        replace(
            flag,
            note=RULE_NOTES.get(flag.rule, ""),
            section="permitted" if flag.rule in PERMITTED_RULES else "needs_review",
        )
        for flag in flags
    ]
    return tuple(sorted(noted, key=lambda f: (f.path, f.line, f.rule, f.detail)))
