"""Interfaces acceptance checks."""

from __future__ import annotations

import ast
from collections.abc import Mapping

from verifier.application.source import (
    imported_names,
    module_bindings,
    read_module,
    type_expression,
)
from verifier.checks.support import passed, require
from verifier.contracts import CheckResult, VerificationContext

__test__ = False

MODEL_FIELDS = {
    "IngestEvent": {
        "corpus_path": ("str", "Path to the JSON corpus file."),
        "refresh": (
            "bool",
            "Rebuild the index if true; otherwise skip existing document IDs.",
        ),
    },
    "Passage": {
        "doc_id": ("str", "ID of the source document in the vector database."),
        "quote": ("str", "Supporting text from the document's title or content."),
    },
    "RetrievedItem": {
        "passages": ("list[Passage]", "Source passages relevant to the query.")
    },
    "GeneratedAnswer": {
        "answer": ("str", "Answer to the user's question."),
        "citations": ("list[Passage]", "Source passages supporting the answer."),
    },
}


def model_mro(
    node: ast.ClassDef,
    imports: Mapping[str, str],
    classes: Mapping[str, ast.ClassDef],
    ancestors: frozenset[str] = frozenset(),
) -> list[str]:
    """Resolve Python's C3 class order without executing submitted classes.

    Args:
        node: Class whose fields will be inspected.
        imports: Unshadowed import aliases in main.py.
        classes: Unique local class declarations available for resolution.
        ancestors: Names already visited on this inheritance path.

    Returns:
        Class names in normal Python method-resolution order.

    Raises:
        CandidateFailure: A base is unresolved, cyclic, or has inconsistent order.
    """
    require(node.name not in ancestors, "Cyclic model inheritance")
    parents = [type_expression(base, imports) for base in node.bases] or ["object"]
    sequences: list[list[str]] = []
    for name in parents:
        if name == "pydantic.BaseModel":
            sequences.append([name, "object"])
        elif name == "object":
            sequences.append([name])
        else:
            require(name in classes, f"Unresolved model base: {name}")
            sequences.append(
                model_mro(classes[name], imports, classes, ancestors | {node.name})
            )
    sequences.append(parents[:])
    order = [node.name]
    while any(sequences):
        sequences = [sequence for sequence in sequences if sequence]
        head = next(
            (
                sequence[0]
                for sequence in sequences
                if not any(sequence[0] in other[1:] for other in sequences)
            ),
            None,
        )
        require(head is not None, "Inconsistent model inheritance order")
        order.append(head)
        for sequence in sequences:
            if sequence[0] == head:
                sequence.pop(0)
    return order


def inherited_fields(
    node: ast.ClassDef,
    imports: Mapping[str, str],
    classes: Mapping[str, ast.ClassDef],
) -> dict[str, list[ast.AST]]:
    """Collect effective declarations using Python's local inheritance order.

    Args:
        node: Required exported Pydantic model.
        imports: Unambiguous import aliases.
        classes: Locally resolvable class declarations, including mixins.

    Returns:
        Required and additional field declarations, with the winning overrides.
    """
    order = model_mro(node, imports, classes)
    require("pydantic.BaseModel" in order, f"{node.name} must inherit BaseModel")
    fields: dict[str, list[ast.AST]] = {}
    for name in reversed(order):
        if name in classes:
            fields.update(
                module_bindings(ast.Module(body=classes[name].body, type_ignores=[]))
            )
    return fields


def check_model(
    node: ast.ClassDef, imports: Mapping[str, str], classes: Mapping[str, ast.ClassDef]
) -> None:
    """Check the required model declarations while permitting additional fields.

    Args:
        node: Source declaration of one required Pydantic model.
        imports: Qualified names of the module's unshadowed imports.
        classes: Local declarations used to resolve inherited required fields.

    Raises:
        CandidateFailure: A required base, field type, description, or requiredness differs.
    """
    fields = inherited_fields(node, imports, classes)
    for name, (annotation, description) in MODEL_FIELDS[node.name].items():
        declarations = fields.get(name, [])
        require(
            len(declarations) == 1 and isinstance(declarations[0], ast.AnnAssign),
            f"Missing or rebound {node.name}.{name}",
        )
        declaration = declarations[0]
        require(
            type_expression(declaration.annotation, imports) == annotation,
            f"Incorrect type for {node.name}.{name}",
        )
        metadata = []
        if (
            isinstance(declaration.annotation, ast.Subscript)
            and type_expression(declaration.annotation.value, imports)
            == "typing.Annotated"
            and isinstance(declaration.annotation.slice, ast.Tuple)
        ):
            metadata = declaration.annotation.slice.elts[1:]
        candidates = [
            value
            for value in [declaration.value, *metadata]
            if isinstance(value, ast.Call)
            and type_expression(value.func, imports) == "pydantic.Field"
        ]
        require(len(candidates) == 1, f"{node.name}.{name} must declare one Field")
        field = candidates[0]
        require(
            declaration.value is None
            or declaration.value is field
            or isinstance(declaration.value, ast.Constant)
            and declaration.value.value is Ellipsis,
            f"{node.name}.{name} must be required",
        )
        require(
            isinstance(field, ast.Call)
            and type_expression(field.func, imports) == "pydantic.Field",
            f"{node.name}.{name} must declare Field metadata",
        )
        descriptions = [
            keyword.value for keyword in field.keywords if keyword.arg == "description"
        ]
        require(
            len(descriptions) == 1
            and isinstance(descriptions[0], ast.Constant)
            and descriptions[0].value == description,
            f"Incorrect description for {node.name}.{name}",
        )
        defaults = [
            *field.args,
            *(keyword.value for keyword in field.keywords if keyword.arg == "default"),
        ]
        require(
            len(defaults) <= 1
            and all(
                isinstance(value, ast.Constant) and value.value is Ellipsis
                for value in defaults
            )
            and all(
                keyword.arg not in {None, "default_factory"}
                for keyword in field.keywords
            ),
            f"{node.name}.{name} must be required",
        )


def test_interfaces(context: VerificationContext) -> CheckResult:
    """Check the declared source contract without executing candidate-controlled code.

    Args:
        context: Submitted workspace; neither its interpreter nor imports are run.

    Returns:
        Evidence of the required declarations. Separate behavioral checks test
        application execution; source inspection does not prove runtime exports.
    """
    bindings = module_bindings(read_module(context.app.root, "main.py"))
    imports = imported_names(bindings)
    require(
        not {"str", "bool", "list"}.intersection(bindings),
        "Required built-in types must not be rebound",
    )
    for name in (*MODEL_FIELDS, "RetrievalMethod", "ingest", "retrieve", "generate"):
        require(
            len(bindings.get(name, [])) == 1, f"Missing or rebound declaration: {name}"
        )
    for name in MODEL_FIELDS:
        node = bindings[name][0]
        require(isinstance(node, ast.ClassDef), f"{name} must be a class declaration")
        classes = {
            key: values[0]
            for key, values in bindings.items()
            if len(values) == 1 and isinstance(values[0], ast.ClassDef)
        }
        check_model(node, imports, classes)
    method = bindings["RetrievalMethod"][0]
    require(
        isinstance(method, (ast.Assign, ast.AnnAssign, ast.TypeAlias)),
        "Missing RetrievalMethod alias",
    )
    require(
        type_expression(method.value, imports)
        == "typing.Literal['bm25','embed','hybrid']",
        "Incorrect RetrievalMethod",
    )
    for name, parameters, result in (
        ("ingest", {"event": "IngestEvent"}, "None"),
        (
            "retrieve",
            {"query": "str", "retrieval_method": "RetrievalMethod"},
            "RetrievedItem",
        ),
        ("generate", {"query": "str"}, "GeneratedAnswer"),
    ):
        node = bindings[name][0]
        require(isinstance(node, ast.AsyncFunctionDef), f"{name} must be async")
        args = node.args
        require(
            [arg.arg for arg in args.args] == list(parameters)
            and not (
                args.posonlyargs
                or args.kwonlyargs
                or args.defaults
                or args.vararg
                or args.kwarg
            ),
            f"Incorrect {name} arguments",
        )
        for arg in args.args:
            require(
                type_expression(arg.annotation, imports) == parameters[arg.arg],
                f"Incorrect {name}.{arg.arg} type",
            )
        require(
            type_expression(node.returns, imports) == result,
            f"Incorrect {name} return type",
        )
    return passed(
        "interfaces",
        "Trusted source inspection verified required model and async function declarations",
    )
