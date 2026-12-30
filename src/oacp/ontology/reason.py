"""Reason over an ontology's RDF graph: OWL 2 RL always, OWL 2 DL when the host can.

Two engines, one answer shape:

* ``rl`` — ``owlrl``'s OWL 2 RL deductive closure. Pure Python, no JVM, bounded by
  the graph's size. It derives class/property hierarchy, individual types,
  ``owl:sameAs`` and the rule-driven inconsistencies (disjoint types, functional
  property clashes).
* ``dl`` — HermiT via ``owlready2`` (needs a JVM). It decides the whole OWL 2 DL
  fragment: unsatisfiable classes, equivalence, the complete classification.

Honesty rules the callers rely on:

* an engine that cannot run says why in ``skipped`` — it never returns an empty
  result that reads like "nothing was inferred";
* :func:`probe_dl` proves the reasoner actually *runs* (a smoke ontology through
  HermiT), because ``import owlready2`` succeeding says nothing about whether the
  JVM or the jar is there;
* nothing here writes to the ontology document: every inference is derived data.
"""

from __future__ import annotations

import io
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from rdflib import BNode, Graph, Literal, URIRef

RL_ENGINE = "owlrl"
DL_ENGINE = "hermit"


class ReasonerUnavailable(LookupError):
    """An explicit ``dl`` / ``rl`` was asked for on a host that cannot run it.

    A ``LookupError`` subclass so callers that only know the base type keep
    working — but distinct enough that a route can tell this refusal apart from
    a ``KeyError`` raised somewhere inside a fetch or a parse.
    """


class UnknownReasoner(ValueError):
    """The engine name is not one of auto / rl / dl (still a ``ValueError``)."""

#: Cost guards. A graph above the cap is reported as ``skipped``, never truncated
#: silently and never reasoned over anyway.
RL_MAX_TRIPLES = 100_000
DL_MAX_TRIPLES = 20_000
RL_TIMEOUT_SECONDS = 5.0
DL_TIMEOUT_SECONDS = 20.0

#: How many inferred entries one list carries before it is cut and flagged.
MAX_INFERRED = 500

#: How long a probe result is trusted before the reasoner is probed again.
PROBE_TTL_SECONDS = 600.0

_OWL = "http://www.w3.org/2002/07/owl#"
_RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
_RDFS = "http://www.w3.org/2000/01/rdf-schema#"
_XSD = "http://www.w3.org/2001/XMLSchema#"

#: Predicates/types that name the machinery, not the ontology's own vocabulary.
_DAML = "http://www.daml.org/2002/03/agents/agent-ont#"
_BUILTIN = (_OWL, _RDF, _RDFS, _XSD, _DAML)

#: Where owlrl writes the clashes it detects (``daml:error``).
_ERROR = "http://www.daml.org/2002/03/agents/agent-ont#error"
_DISJOINT = _OWL + "disjointWith"

_PROBE_LOCK = threading.Lock()
_PROBE_CACHE: dict[str, Any] = {"at": 0.0, "result": None}

#: A two-class ontology with an inference HermiT must make (x : A, A ⊑ B).
_SMOKE_XML = """<?xml version="1.0" encoding="utf-8"?>
<rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"
         xmlns:rdfs="http://www.w3.org/2000/01/rdf-schema#"
         xmlns:owl="http://www.w3.org/2002/07/owl#">
  <owl:Ontology rdf:about="http://oacp.invalid/probe"/>
  <owl:Class rdf:about="http://oacp.invalid/probe#A">
    <rdfs:subClassOf rdf:resource="http://oacp.invalid/probe#B"/>
  </owl:Class>
  <owl:Class rdf:about="http://oacp.invalid/probe#B"/>
  <owl:NamedIndividual rdf:about="http://oacp.invalid/probe#x">
    <rdf:type rdf:resource="http://oacp.invalid/probe#A"/>
  </owl:NamedIndividual>
</rdf:RDF>
"""


# --------------------------------------------------------------------- helpers


def _name(iri: str) -> str:
    """The local name of an IRI (``ex:Person`` → ``Person``)."""
    for sep in ("#", "/"):
        if sep in iri:
            tail = iri.rsplit(sep, 1)[-1]
            if tail:
                return tail
    return iri


def _entity_iri(node: Any) -> str:
    """The named IRI of an owlready2 entity; anonymous class expressions have none.

    ``individual.INDIRECT_is_a`` hands back *anonymous* class expressions too
    (``Declaration ⊓ hasTier.{read}``, a Restriction, …). Reading ``.iri`` off
    those raised AttributeError, which the DL path turned into a ``skipped``
    answer — the whole classification was lost because of a node that never
    had a name to report. Same for ``ancestors()`` and ``classes()``.
    """
    return _named_iri(getattr(node, "iri", None))


def _named_iri(node: Any) -> str:
    """Full IRI of a named non-builtin node (or IRI string), else ``""``.

    rdflib hands back ``URIRef``; owlready2 hands back plain strings. Both are
    the same IRI, so both are accepted — a filter that only knew the first
    silently emptied every DL result. ``Literal`` and ``BNode`` are ``str``
    subclasses in rdflib, so they are refused *before* the string branch: a
    literal is a value, never an IRI.
    """
    if isinstance(node, URIRef):
        iri = str(node)
    elif isinstance(node, (Literal, BNode)):
        return ""
    elif isinstance(node, str):
        iri = node
    else:
        return ""
    if iri.startswith(_BUILTIN):
        return ""
    return iri


def _rdf_list(graph: Any, head: Any) -> list[Any]:
    """Walk an ``rdf:first``/``rdf:rest`` list; stops on cycles and bad data."""
    first = URIRef(_RDF + "first")
    rest = URIRef(_RDF + "rest")
    nil = URIRef(_RDF + "nil")
    items: list[Any] = []
    seen: set[str] = set()
    node = head
    while node is not None and node != nil and len(items) < 128:
        key = str(node)
        if key in seen:
            break
        seen.add(key)
        value = graph.value(node, first)
        if value is None:
            break
        items.append(value)
        node = graph.value(node, rest)
    return items


def _error_key(text: str) -> str:
    """An owlrl error with its ``(a, b)`` pair canonicalised, self-pairs dropped.

    owlrl emits the same clash up to four times (both orders, plus the reflexive
    copies it derives); one conflict per clash is what a reader can use.
    """
    match = re.search(r"\((?P<a>[^,]+), (?P<b>[^)]+)\)", text)
    if not match:
        return text
    left, right = sorted((match.group("a").strip(), match.group("b").strip()))
    if left == right:
        return ""
    return text[: match.start()] + f"({left}, {right})" + text[match.end() :]


def _skipped(engine: str, reason: str, triples: int, duration: float = 0.0, **extra: Any) -> dict[str, Any]:
    """A result that says "not run, and why" — never an empty success."""
    result: dict[str, Any] = {
        "engine": engine,
        "engineVersion": "",
        "consistent": None,
        "unsatisfiable": [],
        "conflicts": [],
        "counts": {
            "triples": triples,
            "inferredTriples": 0,
            "inferredTypes": 0,
            "inferredHierarchy": 0,
            "inferredSameAs": 0,
        },
        "inferred": {"hierarchy": [], "types": [], "sameAs": []},
        "durationMs": int(duration * 1000),
        "skipped": reason,
        "truncated": False,
    }
    result.update(extra)
    return result


def skipped_result(engine: str, reason: str, triples: int, duration: float = 0.0) -> dict[str, Any]:
    """A ``skipped`` result in the shared shape — for callers that never ran an engine."""
    return _skipped(engine, reason, triples, duration)


def _capped(items: list[Any]) -> tuple[list[Any], bool]:
    """The first ``MAX_INFERRED`` entries and whether anything was cut."""
    if len(items) <= MAX_INFERRED:
        return items, False
    return items[:MAX_INFERRED], True


def _result(
    engine: str,
    version: str,
    *,
    triples: int,
    duration: float,
    consistent: bool | None,
    unsatisfiable: list[str],
    conflicts: list[dict[str, str]],
    hierarchy: list[list[str]],
    types: list[list[str]],
    same_as: list[list[str]],
    inferred_triples: int,
    same_as_collected: bool = True,
) -> dict[str, Any]:
    total_hierarchy, total_types, total_same = len(hierarchy), len(types), len(same_as)
    hierarchy, cut_h = _capped(hierarchy)
    types, cut_t = _capped(types)
    same_as, cut_s = _capped(same_as)
    return {
        "engine": engine,
        "engineVersion": version,
        "consistent": consistent,
        "unsatisfiable": unsatisfiable,
        "conflicts": conflicts,
        "counts": {
            "triples": triples,
            "inferredTriples": inferred_triples,
            "inferredTypes": total_types,
            "inferredHierarchy": total_hierarchy,
            # ``null`` = this engine never reports it; ``0`` = collected, none found.
            "inferredSameAs": total_same if same_as_collected else None,
        },
        "inferred": {
            "hierarchy": hierarchy,
            "types": types,
            "sameAs": same_as if same_as_collected else None,
        },
        "durationMs": int(duration * 1000),
        "skipped": "",
        "truncated": cut_h or cut_t or (cut_s and same_as_collected),
    }


# ------------------------------------------------------------------- DL probing


def _java() -> tuple[str, str]:
    """The JVM this host can run: ``(path, version)``, or ``("", reason)``."""
    candidates: list[str] = []
    home = os.environ.get("JAVA_HOME", "").strip()
    if home:
        exe = "java.exe" if os.name == "nt" else "java"
        candidates.append(str(Path(home) / "bin" / exe))
    on_path = shutil.which("java")
    if on_path:
        candidates.append(on_path)
    tried = False
    for path in candidates:
        if not Path(path).exists():
            continue
        tried = True
        try:
            done = subprocess.run(
                [path, "-version"], capture_output=True, text=True, timeout=10, check=False
            )
        except Exception:  # noqa: BLE001 - a JVM that will not answer is simply not there
            continue
        if done.returncode != 0:
            continue
        text = (done.stderr or "") + "\n" + (done.stdout or "")
        version = next((line.strip() for line in text.splitlines() if line.strip()), "")
        return path, version
    if tried:
        return "", "java found but `java -version` failed"
    if home:
        return "", f"no java (JAVA_HOME={home} has no usable bin/{exe} and java not on PATH)"
    return "", "no java (JAVA_HOME unset and java not on PATH)"


def _smoke_dl() -> tuple[bool, str, str]:
    """Run a tiny ontology through HermiT: ``(ok, reason, version)``.

    The whole classification runs under :func:`_run_with_timeout` so a wedged
    JVM cannot hold ``_PROBE_LOCK`` forever: the probe answers "not available"
    and the lock is released.
    """
    try:
        import owlready2
    except Exception as exc:  # noqa: BLE001 - any import failure means "not available"
        return False, f"owlready2 not importable: {exc}", ""
    version = str(getattr(owlready2, "VERSION", "") or "")

    def classify() -> tuple[bool, str]:
        world = owlready2.World()
        try:
            onto = world.get_ontology("http://oacp.invalid/probe")
            with io.BytesIO(_SMOKE_XML.encode("utf-8")) as handle:
                onto.load(fileobj=handle)
            owlready2.sync_reasoner_hermit(onto)
            individuals = list(onto.individuals())
            if not individuals:
                return False, "smoke ontology loaded no individual"
            types = {cls.name for cls in individuals[0].INDIRECT_is_a}
            if "B" not in types:
                return False, f"smoke inference missing (types: {sorted(types)})"
            return True, ""
        finally:
            try:
                world.close()
            except Exception:  # noqa: BLE001
                pass

    ok, value, why = _run_with_timeout(classify, DL_TIMEOUT_SECONDS)
    if not ok:
        return False, f"hermit smoke failed: {why}", version
    good, reason = value
    return bool(good), str(reason), version


def probe_dl(*, refresh: bool = False) -> dict[str, Any]:
    """Whether this host can run OWL 2 DL (HermiT), and the evidence for it.

    Four steps, all of which must pass: ``owlready2`` imports, a JVM answers
    ``-version``, the bundled HermiT jar is present, and a smoke ontology is
    actually classified. The result is cached for :data:`PROBE_TTL_SECONDS`.

    Returns:
        ``{available, engine, version, java, jar, reason, probedAt}``.
    """
    with _PROBE_LOCK:
        cached = _PROBE_CACHE.get("result")
        now = time.time()
        if cached is not None and not refresh and now - float(_PROBE_CACHE.get("at") or 0.0) < PROBE_TTL_SECONDS:
            return dict(cached)

        reason = ""
        version = ""
        java_version = ""
        jar = ""
        available = False

        try:
            import owlready2
        except Exception as exc:  # noqa: BLE001
            owlready2 = None  # type: ignore[assignment]
            reason = f"owlready2 not importable: {exc}"

        if owlready2 is not None:
            try:
                version = str(getattr(owlready2, "VERSION", "") or "")
                jar_path = Path(owlready2.__file__).resolve().parent / "hermit" / "HermiT.jar"
                jar = str(jar_path)
                if not jar_path.exists():
                    reason = f"hermit jar missing: {jar_path}"
                else:
                    java_path, java_version = _java()
                    if not java_path:
                        reason = java_version
                        java_version = ""
                    else:
                        ok, why, smoke_version = _smoke_dl()
                        available = ok
                        reason = why
                        version = version or smoke_version
            except Exception as exc:  # noqa: BLE001 - a probe reports, never raises
                reason = f"probe failed: {type(exc).__name__}: {exc}"

        result = {
            "available": available,
            "engine": DL_ENGINE,
            "version": version,
            "java": java_version,
            "jar": jar,
            "reason": "" if available else reason,
            "probedAt": int(now),
        }
        _PROBE_CACHE["at"] = now
        _PROBE_CACHE["result"] = dict(result)
        return result


def reset_probe_cache() -> None:
    """Forget the cached probe (tests, and ``?reprobe=1``)."""
    with _PROBE_LOCK:
        _PROBE_CACHE["at"] = 0.0
        _PROBE_CACHE["result"] = None


# ------------------------------------------------------------------- RL engine


def reason_rl(
    graph: Any,
    *,
    max_triples: int = RL_MAX_TRIPLES,
    timeout_s: float = RL_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """OWL 2 RL deductive closure (``owlrl``) over an rdflib graph.

    The input graph is not mutated: expansion happens on a copy. What comes back
    is the *increment* — asserted triples stay out of ``inferred`` so a reader can
    always tell what the ontology states from what the rules derived.

    Args:
        graph: rdflib ``Graph`` of the ontology (merged sources).
        max_triples: graphs above this are ``skipped`` (``too_large``), not attempted.
        timeout_s: a closure that took longer is reported as ``skipped`` (``timeout``).
    """
    triples_before = len(graph)
    if triples_before > max_triples:
        return _skipped(
            RL_ENGINE, f"too_large: {triples_before} triples > {max_triples}", triples_before
        )
    try:
        import owlrl
    except Exception as exc:  # noqa: BLE001
        return _skipped(RL_ENGINE, f"owlrl not importable: {exc}", triples_before)

    working = Graph()
    for triple in graph:
        working.add(triple)

    rdf_type = URIRef(_RDF + "type")
    sub_class = URIRef(_RDFS + "subClassOf")
    same_as = URIRef(_OWL + "sameAs")
    disjoint_with = URIRef(_DISJOINT)
    nothing = URIRef(_OWL + "Nothing")
    functional = URIRef(_OWL + "FunctionalProperty")
    inverse_functional = URIRef(_OWL + "InverseFunctionalProperty")

    # What the document itself states — everything else that appears after
    # expansion is an inference.
    asserted_parents = {
        (_named_iri(s), _named_iri(o))
        for s, o in working.subject_objects(sub_class)
        if _named_iri(s) and _named_iri(o)
    }
    asserted_types = {
        (_named_iri(s), _named_iri(o))
        for s, o in working.subject_objects(rdf_type)
        if _named_iri(s) and _named_iri(o)
    }
    asserted_same = {
        tuple(sorted((_named_iri(s), _named_iri(o))))
        for s, o in working.subject_objects(same_as)
        if _named_iri(s) and _named_iri(o)
    }

    started = time.perf_counter()

    def _expand() -> None:
        owlrl.DeductiveClosure(owlrl.OWLRL_Semantics).expand(working)

    ok, _value, why = _run_with_timeout(_expand, timeout_s, label=RL_ENGINE)
    duration = time.perf_counter() - started
    if not ok:
        return _skipped(RL_ENGINE, why, triples_before, duration)

    hierarchy: list[list[str]] = []
    for s, o in working.subject_objects(sub_class):
        child, parent = _named_iri(s), _named_iri(o)
        if not child or not parent:
            continue
        if (child, parent) in asserted_parents:
            continue
        child_name, parent_name = _name(child), _name(parent)
        if child_name == parent_name:  # reflexive closure run off the rules
            continue
        hierarchy.append([child_name, parent_name])

    types: list[list[str]] = []
    nothing_typed: list[str] = []
    for s, o in working.subject_objects(rdf_type):
        subject = _named_iri(s)
        if not subject:
            continue
        if str(o) == str(nothing):
            name = _name(subject)
            if name not in nothing_typed:
                nothing_typed.append(name)
            continue
        cls = _named_iri(o)
        if not cls or (subject, cls) in asserted_types:
            continue
        subject_name, cls_name = _name(subject), _name(cls)
        if subject_name == cls_name:
            continue
        types.append([subject_name, cls_name])

    same_pairs: list[list[str]] = []
    seen_same: set[tuple[str, str]] = set()
    for s, o in working.subject_objects(same_as):
        left, right = _named_iri(s), _named_iri(o)
        if not left or not right or left == right:
            continue
        key = tuple(sorted((left, right)))
        if key in asserted_same or key in seen_same:
            continue
        seen_same.add(key)
        same_pairs.append([_name(left), _name(right)])

    # ---------------------------------------------------------- consistency
    # 1) owlrl reports some clashes itself, as error triples in the DAML
    #    namespace — carry its message rather than re-deriving a worse one.
    conflicts: list[dict[str, str]] = []
    errors: list[str] = []
    for _subject, _predicate, message in working.triples((None, URIRef(_ERROR), None)):
        key = _error_key(str(message))
        if key and key not in errors:
            errors.append(key)
    for message in errors:
        conflicts.append({"kind": "inconsistent", "subject": "", "detail": message})

    # 2) A class whose ancestors include both sides of a disjointness is
    #    unsatisfiable. RL does not derive ``C ⊑ owl:Nothing`` itself (and
    #    ``owl:Nothing ⊑ C``, which it does derive, is an axiom, not evidence),
    #    so the closure is walked here.
    parents_of: dict[str, set[str]] = {}
    for s, o in working.subject_objects(sub_class):
        child, parent = _named_iri(s), _named_iri(o)
        if child and parent:
            parents_of.setdefault(child, set()).add(parent)

    disjoint: set[tuple[str, str]] = set()

    def _add_disjoint(first: Any, second: Any) -> None:
        left, right = _named_iri(first), _named_iri(second)
        if left and right and left != right:
            disjoint.add((left, right))
            disjoint.add((right, left))

    for s, o in working.subject_objects(disjoint_with):
        _add_disjoint(s, o)
    for node in working.subjects(rdf_type, URIRef(_OWL + "AllDisjointClasses")):
        members = _rdf_list(working, working.value(node, URIRef(_OWL + "members")))
        for index, first in enumerate(members):
            for second in members[index + 1 :]:
                _add_disjoint(first, second)

    def _ancestors(cls_iri: str) -> set[str]:
        seen = {cls_iri}
        stack = [cls_iri]
        while stack:
            current = stack.pop()
            for parent in parents_of.get(current, ()):
                if parent not in seen:
                    seen.add(parent)
                    stack.append(parent)
        return seen

    unsatisfiable_iris: list[str] = []
    for cls_iri in sorted(parents_of):
        ancestors = _ancestors(cls_iri)
        if any(left in ancestors and right in ancestors for left, right in disjoint):
            unsatisfiable_iris.append(cls_iri)

    # 3) An individual the rules place in owl:Nothing, when no error triple
    #    already names it (that one comes with owlrl's own explanation).
    mentioned = " ".join(errors)
    for name in nothing_typed:
        if re.search(rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])", mentioned):
            continue
        conflicts.append(
            {
                "kind": "inconsistent_type",
                "subject": name,
                "detail": "the rules derive owl:Nothing as one of its types",
            }
        )

    # 4) A functional property with two values that are not the same thing.
    #    Literals are the case owlrl only marks by deriving a literal sameAs,
    #    which is not a conflict it reports — so the check is done here, and
    #    literals are compared by value (they never merge with an IRI).
    #    An *inverse* functional property is the mirror image: each value may
    #    belong to one subject only, so it is grouped by object instead of by
    #    subject (two people sharing a mailbox clashes; one person with two
    #    mailboxes does not).
    same_groups = _equivalence_groups(working, same_as)

    def _value_key(value: Any) -> tuple[Any, str]:
        if isinstance(value, Literal):
            key: Any = ("literal", str(value), str(value.datatype or ""), str(value.language or ""))
            return key, str(value)
        iri = str(value)
        group = same_groups.get(iri) or {iri}
        return ("named", frozenset(group)), _name(iri)

    def _clashes(prop: Any, *, inverse: bool) -> list[tuple[str, list[str]]]:
        buckets: dict[str, set[Any]] = {}
        for s, o in working.subject_objects(prop):
            subject = _named_iri(s)
            if not subject:
                continue
            if inverse:
                value_iri = _named_iri(o)
                if not value_iri:
                    # A literal value cannot be shared between two subjects in a
                    # way the reasoner would call a clash.
                    continue
                owner, other = value_iri, subject
            else:
                owner, other = subject, o
            buckets.setdefault(owner, set()).add(other)
        found: list[tuple[str, list[str]]] = []
        for owner, values in buckets.items():
            if len(values) < 2:
                continue
            keys: dict[Any, str] = {}
            for value in values:
                key, label = _value_key(value)
                keys.setdefault(key, label)
            if len(keys) > 1:
                found.append((owner, sorted(keys.values())))
        return found

    for prop in working.subjects(rdf_type, functional):
        for owner, labels in _clashes(prop, inverse=False):
            conflicts.append(
                {
                    "kind": "functional",
                    "subject": _name(owner),
                    "detail": (
                        f"{_name(str(prop))} is functional but carries distinct values: "
                        + ", ".join(labels)
                    ),
                }
            )
    for prop in working.subjects(rdf_type, inverse_functional):
        for owner, labels in _clashes(prop, inverse=True):
            conflicts.append(
                {
                    "kind": "inverseFunctional",
                    "subject": _name(owner),
                    "detail": (
                        f"{_name(str(prop))} is inverse functional but is shared by distinct subjects: "
                        + ", ".join(labels)
                    ),
                }
            )

    return _result(
        RL_ENGINE,
        str(getattr(owlrl, "__version__", "") or ""),
        triples=triples_before,
        duration=duration,
        consistent=not conflicts,
        unsatisfiable=sorted({_name(iri) for iri in unsatisfiable_iris}),
        conflicts=conflicts,
        hierarchy=hierarchy,
        types=types,
        same_as=same_pairs,
        inferred_triples=max(0, len(working) - triples_before),
    )


def _equivalence_groups(graph: Any, same_as: Any) -> dict[str, set[str]]:
    """``owl:sameAs`` as closed groups: every IRI maps to its whole equivalence class."""
    parent: dict[str, str] = {}

    def find(node: str) -> str:
        parent.setdefault(node, node)
        while parent[node] != node:
            parent[node] = parent[parent[node]]
            node = parent[node]
        return node

    for s, o in graph.subject_objects(same_as):
        root_s, root_o = find(str(s)), find(str(o))
        if root_s != root_o:
            parent[root_o] = root_s
    groups: dict[str, set[str]] = {}
    for node in list(parent):
        groups.setdefault(find(node), set()).add(node)
    return {node: groups[find(node)] for node in parent}


# ------------------------------------------------------------------- DL engine


def _run_with_timeout(
    fn: Any, timeout_s: float, label: str = DL_ENGINE
) -> tuple[bool, Any, str]:
    """Run ``fn`` in a daemon thread; give up after ``timeout_s``.

    A JVM (or a runaway closure) that will not answer cannot be killed from
    here, so on timeout the thread is abandoned as a daemon — the request
    returns promptly and says which engine was still running.
    """
    box: dict[str, Any] = {}

    def work() -> None:
        try:
            box["value"] = fn()
        except BaseException as exc:  # noqa: BLE001 - carried back to the caller
            box["error"] = exc

    thread = threading.Thread(target=work, daemon=True)
    thread.start()
    thread.join(timeout_s)
    if thread.is_alive():
        return False, None, f"timeout: {label} did not finish within {timeout_s:.0f}s"
    if "error" in box:
        error = box["error"]
        return False, None, f"{type(error).__name__}: {error}"
    return True, box.get("value"), ""


def reason_dl(
    graph: Any,
    *,
    ontology_iri: str = "",
    max_triples: int = DL_MAX_TRIPLES,
    timeout_s: float = DL_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """OWL 2 DL classification through HermiT (``owlready2``).

    What DL adds over RL: unsatisfiable classes are found even without an
    instance, equivalence is decided properly and the hierarchy is complete.
    The graph is loaded into a private owlready2 ``World`` and closed afterwards.

    Args:
        graph: rdflib ``Graph`` of the ontology.
        ontology_iri: the ``owl:Ontology`` IRI, used as the world's ontology name.
        max_triples: graphs above this are ``skipped`` (``too_large``).
        timeout_s: the reasoner is abandoned after this many seconds.
    """
    triples = len(graph)
    if triples > max_triples:
        return _skipped(DL_ENGINE, f"too_large: {triples} triples > {max_triples}", triples)
    try:
        import owlready2
    except Exception as exc:  # noqa: BLE001
        return _skipped(DL_ENGINE, f"owlready2 not importable: {exc}", triples)

    try:
        owl_imports = URIRef(_OWL + "imports")
        if any(graph.triples((None, owl_imports, None))):
            # owlready2 resolves owl:imports itself when loading — straight over the
            # network, bypassing GuardedFetcher's https/private-address guards. The
            # graph handed in is already the merged closure, so drop the import
            # statements from the copy the reasoner sees.
            stripped = Graph()
            for prefix, namespace in graph.namespaces():
                stripped.bind(prefix, namespace)
            for triple in graph:
                stripped.add(triple)
            stripped.remove((None, owl_imports, None))
            xml = stripped.serialize(format="xml")
        else:
            xml = graph.serialize(format="xml")
    except Exception as exc:  # noqa: BLE001 - an engine failure is a skipped result
        return _skipped(DL_ENGINE, f"serialize failed: {type(exc).__name__}: {exc}", triples)
    rdf_type = URIRef(_RDF + "type")
    sub_class = URIRef(_RDFS + "subClassOf")
    asserted_parents = {
        (_named_iri(s), _named_iri(o))
        for s, o in graph.subject_objects(sub_class)
        if _named_iri(s) and _named_iri(o)
    }
    asserted_types = {
        (_named_iri(s), _named_iri(o))
        for s, o in graph.subject_objects(rdf_type)
        if _named_iri(s) and _named_iri(o)
    }
    ontology = URIRef(_OWL + "Ontology")
    for subject in graph.subjects(rdf_type, ontology):
        if isinstance(subject, URIRef):
            ontology_iri = str(subject)
            break
    name = ontology_iri or "http://oacp.invalid/ontology"

    def classify() -> dict[str, Any]:
        world = owlready2.World()
        try:
            onto = world.get_ontology(name)
            with io.BytesIO(xml.encode("utf-8")) as handle:
                onto.load(fileobj=handle)
            inconsistent = False
            try:
                owlready2.sync_reasoner_hermit(onto)
            except owlready2.OwlReadyInconsistentOntologyError:
                inconsistent = True

            hierarchy: list[list[str]] = []
            unsatisfiable: list[str] = []
            unsat_note = ""
            if not inconsistent:
                for cls in onto.classes():
                    child = _entity_iri(cls)
                    if not child:
                        continue
                    ancestors = {_entity_iri(a) for a in cls.ancestors()} - {child}
                    for parent in sorted(a for a in ancestors if a):
                        if (child, parent) not in asserted_parents:
                            hierarchy.append([_name(child), _name(parent)])
                try:
                    for cls in onto.inconsistent_classes():
                        cls_iri = _entity_iri(cls)
                        if cls_iri:
                            unsatisfiable.append(_name(cls_iri))
                except Exception as exc:  # noqa: BLE001
                    # An empty list here reads exactly like "HermiT found no
                    # unsatisfiable class"; carry the failure instead.
                    unsat_note = f"inconsistent_classes() failed: {type(exc).__name__}: {exc}"

            types: list[list[str]] = []
            if not inconsistent:
                for individual in onto.individuals():
                    subject = _entity_iri(individual)
                    if not subject:
                        continue
                    inferred = {_entity_iri(c) for c in individual.INDIRECT_is_a} - {subject}
                    for cls in sorted(c for c in inferred if c):
                        if (subject, cls) not in asserted_types:
                            types.append([_name(subject), _name(cls)])

            return {
                "inconsistent": inconsistent,
                "hierarchy": hierarchy,
                "types": types,
                "unsatisfiable": sorted(set(unsatisfiable)),
                "unsatNote": unsat_note,
            }
        finally:
            try:
                world.close()
            except Exception:  # noqa: BLE001
                pass

    started = time.perf_counter()
    ok, value, why = _run_with_timeout(classify, timeout_s)
    duration = time.perf_counter() - started
    if not ok:
        return _skipped(DL_ENGINE, why, triples, duration)

    inconsistent = bool(value.get("inconsistent"))
    conflicts: list[dict[str, str]] = []
    if inconsistent:
        conflicts.append(
            {
                "kind": "inconsistent",
                "subject": "",
                "detail": "HermiT reports the ontology inconsistent",
            }
        )
    if value.get("unsatNote"):
        conflicts.append(
            {"kind": "unsat_query_failed", "subject": "", "detail": str(value["unsatNote"])}
        )
    version = str(getattr(owlready2, "VERSION", "") or "")
    return _result(
        DL_ENGINE,
        version,
        triples=triples,
        duration=duration,
        consistent=not inconsistent,
        unsatisfiable=value.get("unsatisfiable") or [],
        conflicts=conflicts,
        hierarchy=value.get("hierarchy") or [],
        types=value.get("types") or [],
        same_as=[],
        inferred_triples=len(value.get("hierarchy") or []) + len(value.get("types") or []),
        same_as_collected=False,
    )


# ----------------------------------------------------------------- merge helper


def engine_available(engine: str) -> dict[str, Any]:
    """Whether one engine can run here, in the shape the API reports.

    Accepts both spellings the codebase uses — the short name an API request
    carries (``rl`` / ``dl``) and the engine id a result carries (``owlrl`` /
    ``hermit``). Mixing them up used to send ``rl`` to the DL probe, so an RL
    answer would say DL is unavailable and RL would never run.
    """
    name = (engine or "").strip().lower()
    if name in ("rl", RL_ENGINE):
        try:
            import owlrl

            return {"ok": True, "engine": RL_ENGINE, "version": str(getattr(owlrl, "__version__", "") or "")}
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "engine": RL_ENGINE, "version": "", "reason": f"owlrl not importable: {exc}"}
    probe = probe_dl()
    return {
        "ok": bool(probe["available"]),
        "engine": probe["engine"],
        "version": probe["version"],
        "reason": probe["reason"],
    }


def resolve_engine(requested: str, setting: str, available: dict[str, Any]) -> dict[str, str]:
    """Decide which engine a request runs on: request → setting → auto.

    Returns ``{resolved, requested, engineSource, fallbackReason}`` where
    ``engineSource`` is ``request`` / ``default`` / ``fallback``.

    Raises:
        LookupError: an explicit ``dl`` asked for on a host that cannot run DL —
            the caller answers 503 rather than quietly substituting RL.
    """
    requested = (requested or "").strip().lower() or "auto"
    if requested not in {"auto", "rl", "dl"}:
        raise UnknownReasoner(f"unknown reasoner: {requested}")
    setting = (setting or "auto").strip().lower()
    if setting not in {"auto", "rl", "dl"}:
        setting = "auto"
    dl_ok = bool(available.get("dl", {}).get("ok"))
    rl_ok = bool(available.get("rl", {}).get("ok", True))
    if requested != "auto":
        if requested == "dl" and not dl_ok:
            raise ReasonerUnavailable(
                available.get("dl", {}).get("reason") or "owl 2 dl reasoner unavailable"
            )
        if requested == "rl" and not rl_ok:
            raise ReasonerUnavailable(
                available.get("rl", {}).get("reason") or "owl 2 rl reasoner unavailable"
            )
        return {
            "resolved": requested,
            "requested": requested,
            "engineSource": "request",
            "fallbackReason": "",
        }
    if setting == "dl":
        if dl_ok:
            return {
                "resolved": "dl",
                "requested": requested,
                "engineSource": "default",
                "fallbackReason": "",
            }
        # Pinned to DL but the host cannot run it: the default *is* DL, so
        # answering RL is a fallback and has to read like one — never as if a DL
        # answer existed.
        return {
            "resolved": "rl",
            "requested": requested,
            "engineSource": "fallback",
            "fallbackReason": available.get("dl", {}).get("reason") or "owl 2 dl reasoner unavailable",
        }
    if setting == "auto":
        if dl_ok:
            return {
                "resolved": "dl",
                "requested": requested,
                "engineSource": "default",
                "fallbackReason": "",
            }
        return {
            "resolved": "rl",
            "requested": requested,
            "engineSource": "fallback",
            "fallbackReason": available.get("dl", {}).get("reason") or "owl 2 dl reasoner unavailable",
        }
    return {"resolved": "rl", "requested": requested, "engineSource": "default", "fallbackReason": ""}
