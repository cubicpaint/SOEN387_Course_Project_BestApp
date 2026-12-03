"""Exact notes survive reply loss and reload without crossing account views."""

from pathlib import Path
import shutil
import subprocess

import pytest

from tests.unit.test_appointment_management_frontend import browser_harness

ROOT = Path(__file__).resolve().parents[2]
SCENARIOS = r"""
async function main() {
  const app = createContext(); await new Promise(setImmediate); identify(app); choose(app);
  const notes = '  First\nvisit \u{1f600}  ';
  app.nodes.get('booking-notes').value = notes;
  if (scenario === 'notes_restore') {
    app.queue.push(response(503,{error:{message:'Unavailable'}})); await app.run('book()');
    const initial = app.calls.find(call => call.options.method === 'POST');
    assert.equal(JSON.parse(initial.options.body).notes, notes);
    assert.equal(app.nodes.get('booking-notes').disabled, true);
    const restored = createContext(); await new Promise(setImmediate); identify(restored);
    assert.equal(restored.nodes.get('booking-notes').value, notes);
    restored.nodes.get('booking-notes').value = 'Changed input must not change the retry';
    restored.queue.push(response(201,{id:'apt_one'}),list('apt_one'),response(200,{slots:[]}));
    await restored.run('book()');
    const retry = restored.calls.find(call => call.options.method === 'POST');
    assert.equal(retry.options.body, initial.options.body);
    assert.equal(retry.options.headers['Idempotency-Key'],initial.options.headers['Idempotency-Key']);
    assert.equal(restored.nodes.get('booking-notes').value, '');
  } else if (scenario === 'notes_privacy') {
    app.queue.push(response(503,{error:{message:'Unavailable'}})); await app.run('book()');
    app.run('signOut()');
    assert.equal(app.nodes.get('booking-notes').value, '');
    identify(app,'usr_two');
    assert.equal(app.nodes.get('booking-notes').value, '');
    assert.equal(app.run('pendingForUser()'),undefined);
    identify(app,'usr_one');
    assert.equal(app.nodes.get('booking-notes').value, notes);
    assert.equal(app.nodes.get('booking-notes').disabled, true);
  } else if (scenario === 'notes_unicode_limit') {
    app.nodes.get('booking-notes').value = '\u{1f600}'.repeat(500);
    app.queue.push(response(503,{error:{message:'Unavailable'}})); await app.run('book()');
    const posted = app.calls.find(call => call.options.method === 'POST');
    assert.equal(Array.from(JSON.parse(posted.options.body).notes).length,500);
  } else if (scenario === 'notes_invalid') {
    for (const invalid of ['x'.repeat(501),'\u{1f600}'.repeat(501),'bad\u0000text','\ud800']) {
      app.nodes.get('booking-notes').value = invalid;
      await app.run('book()');
      assert.match(app.nodes.get('booking-status').textContent,/plain-text notes/);
    }
    assert.equal(app.calls.filter(call => call.options.method === 'POST').length,0);
    assert.equal(app.run('pendingBookings.size'),0);
  } else if (scenario === 'notes_empty') {
    app.nodes.get('booking-notes').value = '';
    app.queue.push(response(503,{error:{message:'Unavailable'}})); await app.run('book()');
    const body = JSON.parse(app.calls.find(call => call.options.method === 'POST').options.body);
    assert.deepEqual(body,{slotId:'slot_one',service:'both'});
  } else if (scenario === 'notes_plain_text') {
    const literal = '<script>window.example = 1</script>';
    app.nodes.get('booking-notes').value = literal;
    app.queue.push(response(503,{error:{message:'Unavailable'}})); await app.run('book()');
    assert.equal(JSON.parse(app.calls.find(call => call.options.method === 'POST').options.body).notes,literal);
  } else if (scenario === 'notes_logout') {
    app.run('signOut()');
    assert.equal(app.nodes.get('booking-notes').value,'');
    assert.equal(app.nodes.get('booking-notes').disabled,true);
  } else throw new Error('Unknown scenario');
}
main().catch(error => { console.error(error); process.exitCode = 1; });
"""


@pytest.mark.parametrize("scenario", ["notes_restore", "notes_privacy", "notes_unicode_limit", "notes_invalid", "notes_empty", "notes_plain_text", "notes_logout"])
def test_notes_browser_state(scenario):
    node = shutil.which("node")
    if node is None:
        pytest.skip("Optional Node executable is unavailable")
    result = subprocess.run([node, "-e", browser_harness() + SCENARIOS, str(ROOT / "app/static/app.js"), scenario],
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 0, result.stderr
