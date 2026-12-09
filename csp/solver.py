
from collections import defaultdict
from time import perf_counter

class CSPSolver:
    def __init__(self, variables, domains, constraints):
        self.variables = list(variables)
        self.domains = {
            var: set(domains[var])
            for var in self.variables
        }
        self.constraints = list(constraints)

        self.constraints_by_variable = defaultdict(list)

        for constraint in self.constraints:
            for var in constraint.variables:
                self.constraints_by_variable[var].append(constraint)

        self.nodes = 0
        self.backtracks = 0
        self.propagation_rounds = 0
        self.instrument = False
        self.trace_enabled = False
        self.trace_events = []
        self._trace_last = None
        self.metrics = {}
        self._search_depth = 0
        self.reset_metrics()

    def reset_metrics(self):
        self.nodes = 0
        self.backtracks = 0
        self.propagation_rounds = 0
        self._search_depth = 0

        self.metrics = {
            "initial_candidates": 0,
            "initial_remaining_candidates": 0,
            "initial_candidates_eliminated": 0,
            "initial_propagation_seconds": 0.0,
            "total_propagation_seconds": 0.0,
            "candidates_eliminated": 0,
            "constraint_evaluations": 0,
            "constraint_reductions": 0,
            "constraint_checks": 0,
            "constraint_contradictions": 0,
            "validation_contradictions": 0,
            "max_search_depth": 0,
            "failed_branches": 0,
            "constraint_types": {},
        }
    
    def _trace_event(self, kind, domains, **details):
        """Store only changed domains; reconstructable in either direction."""
        if not self.trace_enabled:
            return
        current = {v: set(values) for v, values in domains.items()}
        changes = []
        if self._trace_last is not None:
            for (r, c) in self.variables:
                before = self._trace_last[(r, c)]
                after = current[(r, c)]
                if before != after:
                    changes.append([r, c, sorted(before), sorted(after)])
        if kind == "propagate" and not changes:
            return
        self.trace_events.append({
            "type": kind, "changes": changes,
            "depth": self._search_depth, **details,
        })
        self._trace_last = current

    def _trace_conflict(self, constraint, domains, error=None):
        """Explain verifiable AllDifferent failures without guessing at culprit cells.

        `cells` contains the direct logical witness. `scope` is only context.
        Other constraint types deliberately return no unsupported diagnosis.
        """
        from itertools import combinations
        
        if not self.trace_enabled:
            return {}
        
        if type(constraint).__name__ != "AllDifferentConstraint":
            return {"conflict_kind": "unclassified", "cells": [],
                    "message": "Constraint rejected this state; exact conflicting cells unavailable."}
        scope = list(constraint.variables)
        def coords(items):
            return [list(v) for v in items]
        # Two assigned copies of a digit directly violate AllDifferent.
        for i, a in enumerate(scope):
            if len(domains[a]) != 1:
                continue
            for b in scope[i + 1:]:
                if domains[a] == domains[b]:
                    value = next(iter(domains[a]))
                    return {"conflict_kind": "duplicate", "cells": coords([a, b]),
                            "value": value,
                            "message": f"R{a[0]+1}C{a[1]+1} and R{b[0]+1}C{b[1]+1} are both {value}."}
        for target in scope:
            if not domains[target]:
                return {"conflict_kind": "empty_domain", "cells": coords([target]),
                        "message": f"R{target[0]+1}C{target[1]+1} has no remaining candidates."}
        # A cell whose remaining digits are all occupied by peer singles.
        # Propagation raises before clearing this domain, so inspect it here.
        if error and str(error) == "Empty domain":
            for target in scope:
                if len(domains[target]) <= 1:
                    continue
                blockers = [v for v in scope if v != target and len(domains[v]) == 1
                            and next(iter(domains[v])) in domains[target]]
                if set().union(*(domains[v] for v in blockers)) >= domains[target]:
                    return {"conflict_kind": "blocked_candidates",
                            "cells": coords([target] + blockers),
                            "message": f"Every candidate for R{target[0]+1}C{target[1]+1} is already forced in this unit."}
        # Naked-subset failure: k cells occupy exactly k digits and leave a
        # different cell with none of its own digits.
        if error and "Naked subset" in str(error):
            for size in range(2, min(constraint.max_subset_size, len(scope)-1)+1):
                pool = [v for v in scope if 1 < len(domains[v]) <= size]
                for group in combinations(pool, size):
                    digits = set().union(*(domains[v] for v in group))
                    if len(digits) != size:
                        continue
                    for target in scope:
                        if target not in group and domains[target] and domains[target] <= digits:
                            return {"conflict_kind": "naked_subset", "cells": coords([*group, target]),
                                    "message": f"The highlighted {size} cells reserve digits {', '.join(map(str,sorted(digits)))}, leaving R{target[0]+1}C{target[1]+1} with no candidates."}
        # Missing digit is a collective contradiction: the whole unit is the
        # witness, not a guessed 'last changed' cell.
        required = getattr(constraint, "required_values", None)
        if required:
            for value in sorted(required):
                if not any(value in domains[v] for v in scope):
                    return {"conflict_kind": "missing_digit", "cells": coords(scope),
                            "value": value,
                            "message": f"Digit {value} has no possible position anywhere in this highlighted unit."}
        return {"conflict_kind": "unclassified", "cells": [],
                "message": "This unit is inconsistent, but the recorder cannot identify a minimal conflict."}

    def propagate(self, domains):
        """
        Propagate constraints until stable.

        Optionally collect detailed constraint statistics.
        """
        start_time = perf_counter() if self.instrument else None

        try:
            while True:
                self.propagation_rounds += 1
                changed = False

                for constraint in self.constraints:
                    if not self.instrument:
                        try:
                            result = constraint.propagate(domains)
                        except ValueError as exc:
                            self._trace_event("contradiction", domains,
                                              reason=type(constraint).__name__, scope=[list(v) for v in constraint.variables],
                                              **self._trace_conflict(constraint, domains, exc))
                            raise
                        if result:
                            changed = True
                        self._trace_event("propagate", domains,
                                          reason=type(constraint).__name__, scope=[list(v) for v in constraint.variables])
                        continue

                    name = type(constraint).__name__

                    stats = self.metrics["constraint_types"].setdefault(
                        name,
                        {
                            "evaluations": 0,
                            "reductions": 0,
                            "candidates_eliminated": 0,
                            "seconds": 0.0,
                            "contradictions": 0,
                            "validation_contradictions": 0,
                        },
                    )

                    # Measure only cells this constraint can change.
                    before = sum(
                        len(domains[var])
                        for var in constraint.variables
                    )

                    constraint_start = perf_counter()

                    try:
                        result = constraint.propagate(domains)

                    except ValueError as exc:
                        stats["contradictions"] += 1
                        self.metrics["constraint_contradictions"] += 1
                        self._trace_event("contradiction", domains,
                                          reason=name, scope=[list(v) for v in constraint.variables],
                                          **self._trace_conflict(constraint, domains, exc))
                        raise

                    finally:

                        elapsed = perf_counter() - constraint_start

                        after = sum(
                            len(domains[var])
                            for var in constraint.variables
                        )

                        eliminated = before - after

                        stats["evaluations"] += 1
                        stats["seconds"] += elapsed
                        stats["candidates_eliminated"] += eliminated

                        self.metrics["constraint_evaluations"] += 1
                        self.metrics["candidates_eliminated"] += eliminated

                        if eliminated > 0:
                            stats["reductions"] += 1
                            self.metrics["constraint_reductions"] += 1

                    if result:
                        changed = True
                    self._trace_event("propagate", domains, reason=name, scope=[list(v) for v in constraint.variables])

                if any(not values for values in domains.values()):
                    self._trace_event("contradiction", domains,
                                      reason="Empty candidate domain",
                                      cells=[list(v) for v in self.variables if not domains[v]],
                                      conflict_kind="empty_domain", message="A cell has no candidates.")
                    return False

                assignment = {
                    var: next(iter(values))
                    for var, values in domains.items()
                    if len(values) == 1
                }
                
                for constraint in self.constraints:
                    if self.instrument:
                        self.metrics["constraint_checks"] += 1

                    if not constraint.is_satisfied(assignment):
                        if self.instrument:
                            name = type(constraint).__name__

                            stats = self.metrics["constraint_types"].setdefault(
                                name,
                                {
                                    "evaluations": 0,
                                    "reductions": 0,
                                    "candidates_eliminated": 0,
                                    "seconds": 0.0,
                                    "contradictions": 0,
                                    "validation_contradictions": 0,
                                },
                            )

                            stats["validation_contradictions"] += 1
                            self.metrics["validation_contradictions"] += 1

                        self._trace_event("contradiction", domains,
                                          reason=type(constraint).__name__, scope=[list(v) for v in constraint.variables],
                                          **self._trace_conflict(constraint, domains))
                        return False

                if not changed:
                    return True

        except ValueError:
            return False

        finally:
            if self.instrument:
                self.metrics["total_propagation_seconds"] += (
                    perf_counter() - start_time
                )


    def select_variable(self, domains):
        """
        MRV: choose the unassigned variable with
        the smallest remaining domain.
        """
        unassigned = [
            var for var in self.variables
            if len(domains[var]) > 1
        ]

        return min(
            unassigned,
            key=lambda var: len(domains[var])
        )

    def backtrack(self, domains, depth=0):
        self._search_depth = depth
        if self.instrument:
            self.metrics["max_search_depth"] = max(
                self.metrics["max_search_depth"], depth
            )

            if depth == 0:
                self.metrics["initial_candidates"] = sum(
                    len(values) for values in domains.values()
                )

                initial_start = perf_counter()

        propagated = self.propagate(domains)

        if self.instrument and depth == 0:
            self.metrics["initial_propagation_seconds"] = (
                perf_counter() - initial_start
            )

            remaining = sum(
                len(values) for values in domains.values()
            )

            self.metrics["initial_remaining_candidates"] = remaining

            self.metrics["initial_candidates_eliminated"] = (
                self.metrics["initial_candidates"] - remaining
            )

        if not propagated:
            self._trace_event("dead_end", domains, reason="Contradiction")
            self.backtracks += 1

            if self.instrument:
                self.metrics["failed_branches"] += 1

            return None

        if all(len(domains[var]) == 1 for var in self.variables):
            solution = {
                var: next(iter(domains[var]))
                for var in self.variables
            }

            if all(
                constraint.is_satisfied(solution)
                for constraint in self.constraints
            ):
                self._trace_event("solution", domains, reason="Solved")
                return solution

            self.backtracks += 1

            if self.instrument:
                self.metrics["failed_branches"] += 1

            return None

        var = self.select_variable(domains)

        for value in sorted(domains[var]):
            self.nodes += 1

            new_domains = {
                v: values.copy()
                for v, values in domains.items()
            }

            new_domains[var] = {value}
            self._search_depth = depth + 1
            self._trace_event("decision", new_domains,
                              cell=list(var), value=value,
                              reason="MRV search decision")

            result = self.backtrack(new_domains, depth + 1)

            if result is not None:
                return result

            self._search_depth = depth
            self._trace_event("backtrack", domains,
                              cell=list(var), value=value,
                              reason="Restore previous branch")

        self.backtracks += 1
        return None
  
    def backtrack_all(self, domains, solutions, limit):
        """
        Search for multiple solutions.

        Stops when the requested number of solutions
        has been found.
        """
        if len(solutions) >= limit:
            return

        if not self.propagate(domains):
            self.backtracks += 1
            return

        # Check whether every variable is assigned.
        if all(
            len(domains[var]) == 1
            for var in self.variables
        ):
            solution = {
                var: next(iter(domains[var]))
                for var in self.variables
            }

            if all(
                constraint.is_satisfied(solution)
                for constraint in self.constraints
            ):
                solutions.append(solution)
            else:
                self.backtracks += 1

            return

        var = self.select_variable(domains)

        for value in sorted(domains[var]):
            if len(solutions) >= limit:
                return

            self.nodes += 1

            new_domains = {
                v: values.copy()
                for v, values in domains.items()
            }

            new_domains[var] = {value}

            self.backtrack_all(
                new_domains, solutions, limit
            )

        self.backtracks += 1

    def solve_all(self, initial_assignment=None, limit=2):
        """
        Find up to 'limit' solutions.

        Returns a list of solution dictionaries.
        """
        if limit < 1:
            raise ValueError("Solution limit must be >= 1")

        self.nodes = 0
        self.backtracks = 0
        self.propagation_rounds = 0

        domains = {
            var: values.copy()
            for var, values in self.domains.items()
        }

        initial_assignment = initial_assignment or {}

        for var, value in initial_assignment.items():
            if var not in domains or value not in domains[var]:
                return []

            domains[var] = {value}

        solutions = []

        self.backtrack_all(domains, solutions, limit)

        return solutions
    
    def solve(self, initial_assignment=None):
        self.reset_metrics()

        domains = {
            var: values.copy()
            for var, values in self.domains.items()
        }

        initial_assignment = initial_assignment or {}

        for var, value in initial_assignment.items():
            if var not in domains or value not in domains[var]:
                return None

            domains[var] = {value}

        if self.trace_enabled:
            self.trace_events = []
            self._trace_last = None
            self._trace_event("start", domains, reason="Initial givens")
        return self.backtrack(domains)
