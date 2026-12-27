/**
 * Wake-word matcher cases.
 *
 * Run through `python -m pytest tests/test_wakeword.py`, which compiles
 * wakeword.ts with the project's own TypeScript and executes this with node.
 * Kept as plain JS so it needs no test framework and no new dependency.
 *
 * Usage: node wakeword.test.cjs <path-to-compiled-wakeword.js>
 */
const { matchWakeWord, editDistance } = require(process.argv[2]);

let pass = 0;
const failures = [];

function check(name, got, want) {
  if (JSON.stringify(got) === JSON.stringify(want)) pass += 1;
  else failures.push(`${name}\n     got  ${JSON.stringify(got)}\n     want ${JSON.stringify(want)}`);
}

/** The wake word is present, and `rest` is what followed it. */
function hit(name, transcript, wake, rest) {
  const m = matchWakeWord(transcript, wake);
  check(name, { hit: m.hit, rest: m.rest }, { hit: true, rest });
}

/** The wake word is absent — this must not fire. */
function miss(name, transcript, wake) {
  check(name, matchWakeWord(transcript, wake).hit, false);
}

// -- the case that was broken: a bare wake word, said and then paused on ------
hit('bare wake word', 'Orion', 'orion', '');
hit('bare with full stop', 'Orion.', 'orion', '');
hit('bare with comma', 'orion,', 'orion', '');

// -- wake word and command in one utterance ----------------------------------
hit('wake + command', "orion what's my CPU doing", 'orion', 'what s my cpu doing');
hit('wake + short command', 'orion sleep', 'orion', 'sleep');
hit('comma separated', 'Orion, open Spotify', 'orion', 'open spotify');

// -- mishearings Chrome actually returns for "Orion" -------------------------
hit("o'ryan", "O'Ryan what is the weather", 'orion', 'what is the weather');
hit('orian', 'orian sleep', 'orion', 'sleep');
hit('oreon', 'Oreon, run the tests', 'orion', 'run the tests');
hit('oryan', 'oryan', 'orion', '');
hit('orien', 'orien status', 'orion', 'status');

// -- the wake word need not start the sentence -------------------------------
hit('leading filler', 'um orion what time is it', 'orion', 'what time is it');
hit('mid sentence', 'so orion open the developer panel', 'orion', 'open the developer panel');

// -- multi-word wake words ----------------------------------------------------
hit('hey orion', 'hey orion turn on the lights', 'hey orion', 'turn on the lights');
hit('hey orion bare', 'Hey Orion', 'hey orion', '');
hit('hey + misheard', 'hey orian play music', 'hey orion', 'play music');
miss('leading word is required', 'orion play music', 'hey orion');

// -- must not fire ------------------------------------------------------------
miss('empty', '', 'orion');
miss('unrelated speech', 'what is the weather today', 'orion');
miss('similar english word', 'the harvest was good', 'orion');
miss('service', 'restart the service please', 'orion');
miss('too far away', 'marvellous', 'orion');

// -- custom wake words --------------------------------------------------------
hit('custom friday', 'friday what is my schedule', 'friday', 'what is my schedule');
hit('custom computer', 'computer status report', 'computer', 'status report');
hit('short word exact', 'max sleep', 'max', 'sleep');
miss('short words match strictly', 'man', 'max');

// -- edit distance ------------------------------------------------------------
check('distance identical', editDistance('orion', 'orion'), 0);
check('distance one substitution', editDistance('orian', 'orion'), 1);
check('distance one deletion', editDistance('orin', 'orion'), 1);
check('distance is capped', editDistance('completely', 'different', 3), 4);

if (failures.length) {
  console.log(`${failures.length} FAILED:\n  - ${failures.join('\n  - ')}`);
  process.exit(1);
}
console.log(`${pass} wake-word cases passed`);
