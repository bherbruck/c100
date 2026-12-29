'use strict';

// Use the same grammar engine and regex dialect as VS Code.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const tm = require('vscode-textmate');
const onig = require('vscode-oniguruma');
const { contributes } = require('./package.json');
const read = file => fs.readFileSync(path.resolve(__dirname, file), 'utf8');

async function test() {
  const [language] = contributes.languages;
  const [binding] = contributes.grammars;
  assert.equal(language.id, 'c100');
  assert.deepEqual(language.extensions, ['.c100']);
  assert.equal(binding.language, language.id);
  assert.equal(binding.scopeName, 'source.c100');
  const config = JSON.parse(read(language.configuration));
  assert.deepEqual(config.comments, { lineComment: '//', blockComment: ['/*', '*/'] });
  assert.deepEqual(config.brackets, config.autoClosingPairs.map(p => [p.open, p.close]));
  assert.deepEqual('#check x_3 1.25e-8'.match(new RegExp(config.wordPattern, 'g')),
                   ['#check', 'x_3', '1.25e-8']);

  await onig.loadWASM(fs.readFileSync(require.resolve('vscode-oniguruma/release/onig.wasm')));
  const raw = tm.parseRawGrammar(read(binding.path), binding.path);
  assert.equal(raw.scopeName, binding.scopeName);
  assert.deepEqual(raw.fileTypes, ['c100']);
  const registry = new tm.Registry({
    onigLib: Promise.resolve({
      createOnigScanner: sources => new onig.OnigScanner(sources),
      createOnigString: text => new onig.OnigString(text)
    }),
    loadGrammar: async name => name === raw.scopeName ? raw : null
  });
  const grammar = await registry.loadGrammar(binding.scopeName);
  function tokens(source) {
    const all = [];
    let state = tm.INITIAL;
    for (const line of source.split(/\r?\n/)) {
      const result = grammar.tokenizeLine(line, state);
      state = result.ruleStack;
      for (const t of result.tokens) {
        all.push([line.slice(t.startIndex, t.endIndex), t.scopes.at(-1)]);
      }
    }
    assert.equal(state.depth, 1, 'left an open comment or module path');
    return all;
  }
  function expect(rows, text, scope, count = 1) {
    const found = rows.filter(([lexeme]) => lexeme === text);
    assert.equal(found.filter(([, name]) => name === scope + '.c100').length, count,
                 JSON.stringify({ text, scope, found }));
  }

  const sample = tokens(read('example.c100'));
  expect(sample, 'highlighting', 'entity.name.namespace');
  expect(sample, 'Header', 'entity.name.type', 2);
  expect(sample, 'identity', 'entity.name.function', 2);
  expect(sample, '::', 'keyword.operator');
  expect(sample, 'count', 'variable.other.member', 2);
  expect(sample, 'requires', 'storage.modifier.directive');
  expect(sample, 'ensures', 'storage.modifier.directive');
  expect(sample, 'check', 'storage.modifier.directive', 2);
  expect(sample, 'result', 'variable.language.result');
  expect(sample, '<=', 'keyword.operator', 2);

  const comments = tokens('import std./* ; */async;\r\n/* #pure\r\nreturn /* inner */ i32 f() // #prove');
  expect(comments, 'async', 'entity.name.namespace');
  expect(comments, ' #pure', 'comment.block');
  expect(comments, 'return /* inner ', 'comment.block');
  expect(comments, 'i32', 'storage.type');
  expect(comments, ' #prove', 'comment.line.double-slash');
  const decimal = tokens('f32 x2 = -1.5e+23; f64 y = 3E-7; return 12.len + 2.0;');
  for (const number of ['1.5e+23', '3E-7', '2.0']) expect(decimal, number, 'constant.numeric.float');
  expect(decimal, '12', 'constant.numeric.integer');
  expect(decimal, 'len', 'variable.other.member');
  assert.deepEqual(tokens('f32x false_positive identity2').filter(([, s]) => s !== 'source.c100'), []);

  // Both sides of the point need digits. Take a full exponent before
  // classifying bad suffixes, and never color fragments as valid numbers.
  const numbers = tokens('18446744073709551615 01.20E+003 0e0 1e-400 2.0.len');
  expect(numbers, '18446744073709551615', 'constant.numeric.integer');
  for (const literal of ['01.20E+003', '0e0', '1e-400', '2.0'])
    expect(numbers, literal, 'constant.numeric.float');
  expect(numbers, 'len', 'variable.other.member');
  for (const bad of ['10u32', '0xff', '1_000', '1.2f', '2E', '2e+', '3.5E-x', '1.0e-3foo']) {
    const rows = tokens(bad);
    expect(rows, bad, 'invalid.illegal.numeric');
    assert(!rows.some(([, scope]) => scope.startsWith('constant.numeric.')));
  }

  const suffix = tokens('1e2e-3');
  expect(suffix, '1e2e', 'invalid.illegal.numeric');
  expect(suffix, '-', 'keyword.operator');
  expect(suffix, '3', 'constant.numeric.integer');

  const flags = tokens('#pure #noalloc #noblock #terminates #extern_c\n' +
    '#effects /* ) */ (alloc, external, external_write, block,\n' +
    '  suspend, spawn, io, clock, random, foreign) async fn() -> void #effects();\n' +
    'while (n > 0) #invariant(n >= 0) #decreases(n) { #prove(n != 0); }');
  for (const name of ['pure', 'noalloc', 'noblock', 'terminates', 'extern_c',
                      'invariant', 'decreases', 'prove'])
    expect(flags, name, 'storage.modifier.directive');
  expect(flags, 'effects', 'storage.modifier.directive', 2);
  for (const name of ['alloc', 'external', 'external_write', 'block', 'suspend',
                      'spawn', 'io', 'clock', 'random', 'foreign'])
    expect(flags, name, 'support.constant.effect');
  expect(flags, 'async', 'storage.modifier');
  const calls = ['alloc', 'free', 'view', 'view_mut', 'borrow_fn', 'parallel_map',
    'parallel_try_map', 'yield_now', 'sleep_ticks', 'now_ticks', 'request_cancel',
    'cancelled', 'read_byte', 'finite', 'abs', 'fma', 'f32_bits', 'f64_bits',
    'f32_from_bits', 'f64_from_bits', 'real', 'rational'];
  for (const name of calls) {
    expect(tokens(name + ' (x)'), name, 'support.function');
    expect(tokens('lib.' + name + '(x)'), name, 'entity.name.function');
    expect(tokens('p.' + name + ';'), name, 'variable.other.member');
    expect(tokens(name + '_local()'), name + '_local', 'entity.name.function');
  }
  expect(tokens('(parallel_map)(a,b,copy,2)'), 'parallel_map', 'support.function');
  expect(tokens('type Transform = fn_ref(i32) -> i32;'), 'fn_ref', 'storage.type');
  expect(tokens('lib.fn_ref()'), 'fn_ref', 'entity.name.function');

  const parallel = tokens('parallel for (i in input, 3) { output[i] = job(input[i]); }\n' +
    'parallel { left = job(a); right = job(b); }\nparallel {\n left=work(a); right=work(b);\n}');
  expect(parallel, 'parallel', 'keyword.control', 3);
  expect(parallel, 'for', 'keyword.control');
  expect(parallel, 'in', 'keyword.control');
  expect(parallel, 'i', 'variable.other.index');
  expect(parallel, 'job', 'entity.name.function', 3);
  const ordinary = tokens('parallel(x); foo.parallel(); for(x); p.in = parallel { value: 1 };');
  for (const word of ['parallel', 'for', 'in']) expect(ordinary, word, 'keyword.control', 0);
  expect(ordinary, 'parallel', 'entity.name.function', 2);

  const forms = tokens('pub#pure async Result<T, E> read<T, E>(own u8* p) {\n' +
    'scope { auto child = spawn work(move p); match (await child) {\n' +
    'Ok(n) => { return Ok(n); } Err(e) => { return Err(e); } } } }');
  for (const name of ['pub', 'async', 'own']) expect(forms, name, 'storage.modifier');
  for (const name of ['scope', 'spawn', 'match', 'await', 'return'])
    expect(forms, name, 'keyword.control', name === 'return' ? 2 : 1);
  expect(forms, 'read', 'entity.name.function');
  expect(forms, 'Result', 'support.type');
  expect(forms, 'move', 'keyword.operator');
  expect(forms, '=>', 'keyword.operator', 2);
  expect(forms, 'Ok', 'constant.language.variant', 2);

  if (process.argv.includes('--repository')) {
    for (const [file, name, scope, count] of [
      ['parallel/batch', 'parallel_map', 'support.function', 1],
      ['parallel/try_map', 'parallel_try_map', 'support.function', 2],
      ['clock', 'now_ticks', 'support.function', 3],
      ['borrowed', 'borrow_fn', 'support.function', 1],
      ['numerical/accuracy', 'rational', 'support.function', 1],
      ['seed_library', 'external_write', 'support.constant.effect', 1]
    ]) expect(tokens(read('../../examples/' + file + '.c100')), name, scope, count);
    const { execFileSync } = require('node:child_process');
    const cwd = path.resolve(__dirname, '../..');
    const names = execFileSync('git', ['ls-files', '-z', '--', '*.c100'], {
      cwd, encoding: 'utf8'
    }).split('\0').filter(Boolean);
    assert(names.includes('compiler/seed.c100'), 'expected a full C100 checkout');
    // The public chart needs a registered Linguist language. Show how
    // the checkout's explicit rules filter our sources independently.
    const attrs = execFileSync('git', ['check-attr', '--cached', '-z', '--stdin',
      'linguist-detectable', 'linguist-language'], {
      cwd, encoding: 'utf8', input: names.join('\0') + '\0'
    }).split('\0');
    assert.equal(attrs.pop(), '');
    assert.equal(attrs.length, names.length * 6);
    const included = new Set();
    for (const [index, name] of names.entries()) {
      const [file, key, flag, again, languageKey, override] = attrs.slice(index * 6, index * 6 + 6);
      assert.deepEqual([file, key, again, languageKey], [name, 'linguist-detectable', name, 'linguist-language']);
      assert(['set', 'unset'].includes(flag), 'missing explicit C100 detection rule for ' + name);
      assert(['unspecified', 'C100'].includes(override), 'unexpected language override for ' + name);
      if (flag === 'set') included.add(name);
    }
    assert(included.has('compiler/seed.c100'), 'the compiler should be marked detectable');
    assert(!included.has('bench/geometry.c100'), 'benchmarks should be excluded');
    let includedBytes = 0;
    // Only literal labels reach the Actions summary, even for unusual paths.
    const areas = ['compiler', 'tools', 'std', 'examples', 'bench', 'tests', 'editors'];
    const totals = new Map([...areas, 'Other', 'Total'].map(key => [key, { files: 0, bytes: 0 }]));
    let count = 0;
    for (const name of names) {
      assert(language.extensions.includes(path.extname(name)), name);
      const file = path.join(cwd, name);
      assert(fs.lstatSync(file).isFile(), name);
      const source = fs.readFileSync(file);
      if (included.has(name)) includedBytes += source.length;
      const text = source.toString('utf8');
      const dir = name.split('/', 1)[0];
      for (const key of [areas.includes(dir) ? dir : 'Other', 'Total']) {
        const row = totals.get(key);
        row.files++;
        row.bytes += source.length;
      }
      // Invalid programs are fixtures too. Keep lexical state within a
      // file, including inside the compiler's packed runtime sections.
      let state = tm.INITIAL;
      for (const line of text.split(/\r?\n/)) {
        const result = grammar.tokenizeLine(line, state, 10000);
        assert(!result.stoppedEarly, name);
        assert(result.tokens.every(token => token.scopes[0] === binding.scopeName), name);
        count += result.tokens.length;
        state = result.ruleStack;
      }
    }
    console.log(`C100 TextMate checked ${names.length} files and ${count} tokens`);
    const report = [
      '## C100 source inventory', '',
      '| Directory | .c100 files | Bytes |', '|---|---:|---:|',
      ...Array.from(totals, ([dir, row]) => row.files ?
        `| ${dir} | ${row.files} | ${row.bytes} |` : '').filter(Boolean),
      '', 'The total includes tests, benchmarks and packed compiler data.', '',
      `The repository marks **${included.size} files** (**${includedBytes} bytes**) as detectable`,
      `and excludes ${names.length - included.size} .c100 files from language statistics.`,
      'GitHub still needs to register C100 in Linguist before the language can appear in its chart.', ''
    ].join('\n');
    console.log(report);
    if (process.env.GITHUB_STEP_SUMMARY) fs.appendFileSync(process.env.GITHUB_STEP_SUMMARY, report);
  }
  registry.dispose();
  console.log('C100 TextMate scopes and language configuration passed');
}

test().catch(error => { console.error(error); process.exitCode = 1; });
