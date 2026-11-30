const assert = require('node:assert/strict');
const {unique, timestamp} = require('../web/unique.js');
const result = unique([
  {ProspectAutoId: 12, ModifiedOn: '2026-11-05 01:00:00', FirstName: 'Old'},
  {ProspectAutoId: '12', ModifiedOn: '2026-11-05 03:00:00', FirstName: 'Latest'},
  {ProspectAutoId: 12, ModifiedOn: '2026-11-05 02:00:00', FirstName: 'Middle'},
  {ProspectID: 'fallback', ModifiedOn: '2026-11-05T04:00:00Z'},
  {},
]);
assert.equal(result.rows.length, 2);
assert.equal(result.missing, 1);
assert.equal(result.rows.find(row => row.ProspectAutoId).FirstName, 'Latest');
assert.equal(unique([{ProspectAutoId: 1}, {ProspectAutoId: 2}]).rows.length, 2);
assert.equal(unique([{ProspectAutoId: 1, FirstName: 'a'}, {ProspectAutoId: 1, FirstName: 'b'}]).rows[0].FirstName, 'b');
assert.equal(timestamp('2026-11-05 05:30:00'), timestamp('2026-11-05T11:00:00+05:30'));
assert.equal(timestamp('invalid'), -Infinity);
console.log('Unique lead identity, latest-version selection and timestamp checks passed.');
