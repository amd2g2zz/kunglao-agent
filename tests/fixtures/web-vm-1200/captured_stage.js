// captured_stage.js — fixture "decoded second-stage" VM for the web lane.
//
// The mock harness serves this source inside the page's code-evaluation
// wrapper; the test captures it exactly the way the playbook's eval/Function
// hook captures a real second stage, persists it under
// evidence/runtime-scripts/, and runs it with
// templates/web/vm_runner.js.tmpl.
//
// Shape: a bytecode dispatch loop (F2-style) whose output is a dynamic
// token over the session inputs (timestamp + seed cookie). It is inert
// outside a sandbox: no network, no host filesystem, no timers.
(function () {
  'use strict';
  var BYTECODE = [17, 101, 43, 7, 211, 89, 3, 149,
                  61, 23, 197, 11, 71, 131, 5, 97];

  function toInt32(x) {
    return x | 0;
  }

  function seedOf(text) {
    var seed = 0;
    for (var i = 0; i < text.length; i++) {
      seed = toInt32(seed * 31 + text.charCodeAt(i));
    }
    return seed;
  }

  function vm(seed, ts) {
    var acc = seed;
    for (var pc = 0; pc < BYTECODE.length; pc++) {
      acc = toInt32(acc * 31 + BYTECODE[pc] + (ts & 0xff));
      acc = toInt32(acc ^ ((acc >>> 15) & 0x1ffff));
    }
    return (acc >>> 0).toString(16).padStart(8, '0');
  }

  globalThis.__stage_export = {
    compute: function (inputs) {
      var seed = seedOf(String(inputs.seed_cookie || ''));
      var ts = Number(inputs.ts) || 0;
      return 'T=' + vm(seed, ts);
    }
  };
})();
