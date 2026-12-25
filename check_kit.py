"""Check that requirements, evals and tasks refer to each other correctly."""
import re, sys, yaml
spec, tasks = open("SPEC.md").read(), open("TASKS.md").read()
reqs = {m[1]: m[2] for m in re.finditer(r"^\| ([A-Z]{3}-\d\d) \| (R\d) \|", spec, re.M)}
evals = {e["id"]: e for e in yaml.safe_load(open("evals/evals.yaml"))["evals"]}
covered = {r for e in evals.values() for r in e["covers"]}
rid, eid = r"\b(?:ING|RSK|EXP|REV|RPT|MLO|SEC|OPS|TEN)-\d\d\b", r"E-[A-Z]{3,4}-\d\d"
strip = re.sub(eid, "", tasks); in_tasks, ev_tasks = set(re.findall(rid, strip)), set(re.findall(eid, tasks))
err = [f"{r}: no eval" for r in reqs if r not in covered] + [f"{r}: no task" for r in reqs if r not in in_tasks]
err += [f"{r}: unknown requirement" for r in (covered | in_tasks) - set(reqs)]
err += [f"{e}: unknown eval" for e in ev_tasks - set(evals)] + [f"{e}: not used by a task" for e in set(evals) - ev_tasks]
err += [f"{e['id']}: covers {r}, due in {reqs[r]}, but runs in {e['release']}" for e in evals.values() for r in e["covers"]
        if r in reqs and e["release"] > reqs[r] and not any(r in x["covers"] and x["release"] <= reqs[r] for x in evals.values())]
print("\n".join(err) or f"OK: {len(reqs)} requirements, {len(evals)} evals, all linked"); sys.exit(bool(err))
