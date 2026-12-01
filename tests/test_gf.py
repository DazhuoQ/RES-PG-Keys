"""GF and every ablation variant against the complete integer program
(HiGHS): the same optimum, or both infeasible, and a valid intervention.

Usage: python -m tests.test_gf [N]      (N random seeds, default 3000)
       or: pytest tests
"""
import random
import sys

from respg import methods

from .instances import random_instance, running_example

EXACT = ["GF", "GF-base"] + [f"GF+{c}" for c in methods.ABLATION]


def outcome(r):
    return r["cost"] if r["z"] is not None else r["status"]


def check(inst):
    ref = outcome(methods.run("HiGHS", inst, 120))
    bad = []
    for m in EXACT:
        r = methods.run(m, inst, 120)
        if outcome(r) != ref or (r["z"] is not None and not r["valid"]):
            bad.append((m, outcome(r), ref))
    return bad


def test_running_example():
    inst = running_example()
    assert check(inst) == []
    assert methods.run("GF", inst)["cost"] == 6          # Example 4
    res = methods.run("RES", inst)                       # deleting f1 breaks kappa_emp
    assert res["cost"] == 1 and not res["valid"]


def random_instances(n):
    for s in range(n):
        rnd = random.Random(s)
        keys = ["emp"] + [k for k in ("mgr", "city", "act", "men") if rnd.random() < 0.5]
        modes = {"emp": rnd.choice(["ID", "ID", "EM", "ES", "E"]), "mgr": rnd.choice(["E", "EM", "ID"]),
                 "city": rnd.choice(["E", "E", "EM"]), "men": rnd.choice(["ES", "ID", "E"])}
        W = rnd.randint(4, 14)
        kw = dict(W=W, C=rnd.randint(1, max(2, W // 3)), M=rnd.randint(2, max(3, W // 2)), H=rnd.randint(1, 4),
                  reserves=rnd.randint(1, 3), p_mgr=rnd.random() * 0.5, keys=tuple(keys), modes=modes,
                  hub_editable=rnd.random() < 0.25, target=rnd.choice(["single", "pair", "path", "mentor"]),
                  n_targets=rnd.randint(1, 3), mentors=rnd.randint(2, 6))
        try:
            inst = random_instance(s, **kw)
        except AssertionError:
            continue
        if inst.witnesses:
            yield s, inst


def test_random(n=1000):
    for s, inst in random_instances(n):
        assert check(inst) == [], (s, check(inst))


if __name__ == "__main__":
    test_running_example()
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 3000
    k, bad = 0, 0
    for s, inst in random_instances(n):
        k += 1
        for b in check(inst):
            bad += 1
            print("seed", s, *b)
    print("running example ok;", k, "random instances,", bad, "mismatches")
