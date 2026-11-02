import assert from 'node:assert/strict';
import test from 'node:test';
import { runWithRecovery } from '../src/runRecovery.ts';

test('completion, interruption and cancellation recover once without resending', async () => {
  for (const fail of [false, true]) {
    let sends = 0, recovered = [], received = [];
    const run = runWithRecovery(async receive => {
      sends++;
      receive({ type: 'delta', skill_call_id: 'one', text: 'saved' });
      if (fail) throw new Error('cancelled');
      receive({ type: 'completed', skill_call_id: 'one' });
    }, event => received.push(event), async id => { recovered.push(id); });
    if (fail) await assert.rejects(run, /cancelled/); else await run;
    assert.equal(sends, 1); assert.deepEqual(recovered, ['one']); assert.ok(received.length);
  }
});
test('no identifier never guesses a recovery target and preserves failures', async () => {
  await assert.rejects(runWithRecovery(async () => { throw new Error('offline'); }, () => {}, async () => { assert.fail(); }), /offline/);
});
test('recovery error preserves the original interruption', async () => {
  await assert.rejects(runWithRecovery(async receive => {
    receive({ type: 'delta', skill_call_id: 'one' }); throw new Error('interrupted');
  }, () => {}, async () => { throw new Error('read failed'); }), error => error instanceof AggregateError && error.errors.length === 2);
});
