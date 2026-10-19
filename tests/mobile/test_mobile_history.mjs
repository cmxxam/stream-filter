import assert from "node:assert/strict";
import test from "node:test";
import {referenceIds} from "../../src/stream_filter/server/static/mobile/minutes.js";
import {filteredTopics} from "../../src/stream_filter/server/static/mobile/history.js";

test("references use source ids or a unique decision mapping, never seq as sentence id", () => {
  const rows=[{source_id:2,decisions:[{seq:37}]},{source_id:5,decisions:[{seq:38}]}];
  assert.deepEqual(referenceIds({source_ids:[2,99]},rows),[2]);
  assert.deepEqual(referenceIds({source_seqs:[37]},rows),[2]);
  assert.deepEqual(referenceIds({source_seqs:[2]},rows),[]);
  assert.deepEqual(referenceIds({source_seqs:[37]},[...rows,{source_id:7,decisions:[{seq:37}]}]),[]);
});
test("history filters preserve meeting identity and do not modify the source list", () => {
  const topics=[{name:"one",locked:false,meetings:[{id:"a",name:"Session A",started_at:"2026-10-19T09:00:00"},{id:"b",name:"Session B",started_at:"2026-10-18T09:00:00"}]}];
  assert.equal(filteredTopics(topics,{date:"2026-10-19",name:"a",topic:"one"})[0].meetings[0].id,"a");
  assert.equal(topics[0].meetings.length,2);
});
