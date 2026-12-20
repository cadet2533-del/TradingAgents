// Appended to the four reviewed functions by probe.py. No host worker can start here.
const assert = require("node:assert/strict");
const planner = new Schedule();
planner.config = {maxConcurrent: 4, maxWriters: 2, worktreeIsolation: true};
function plan(workers) {
  return planner.buildDependencyLevels(workers).flatMap(level => planner.partitionLevel(level));
}
const flat = groups.flat().map(id => ({id, readOnly: true}));
const sizes = batches => batches.map(b => b.length);
const single = plan(flat);
const writers = plan(flat.map(w => ({...w, readOnly: false, worktreePath: "/trial/" + w.id})));
const explicit = [];
let previous = [];
for (const phase of ["initial", "final"]) {
  for (const group of groups) {
    const batch = group.map(role => ({id: phase + "-" + role, dependsOn: previous, readOnly: true}));
    explicit.push(...batch);
    previous = batch.map(w => w.id);
  }
}
const waves = plan(explicit);
assert.deepEqual(waves.map(b => b.map(w => w.id)),
  ["initial", "final"].flatMap(phase => groups.map(group => group.map(role => phase + "-" + role))));
assert.deepEqual(sizes(single), [4, 4, 4, 1]);
assert.deepEqual(sizes(writers), [2, 2, 2, 2, 2, 2, 1]);
assert.throws(() => plan([...flat, flat[0]]), /duplicate/);
assert.throws(() => plan([{id: "a", dependsOn: ["a"]}]), /cycle/);
assert.throws(() => plan([{id: "a", dependsOn: ["b"]}]), /missing/);
assert.throws(() => plan([{id: "a"}, {id: "b"}]), /worktree/);
function tally(yes, no, total, strategy = "quorum") {
  const votes = Object.fromEntries(flat.slice(0, yes + no).map((w, index) => [w.id, index < yes]));
  return tryResolveProposal({votes, strategy, quorumPreset: "unanimous"}, total);
}
const vote = {
  raft_7: tally(7, 0, 13, "raft"), bft_9: tally(9, 0, 13, "bft"),
  unanimous_13: tally(13, 0, 13), unanimous_12: tally(12, 0, 13),
  unanimous_one_no: tally(12, 1, 13), same_12_given_roster_12: tally(12, 0, 12)
};
assert.deepEqual(Object.values(vote), ["approved", "approved", "approved", null, "rejected", "approved"]);
console.log(JSON.stringify({vote, scheduling: {flat_read: sizes(single), flat_write: sizes(writers),
  explicit_dependencies: sizes(waves), exact_role_order: true,
  rejected: ["duplicate", "cycle", "missing_dependency", "writer_without_worktree"]}}));
