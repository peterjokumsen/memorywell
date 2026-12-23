import { describe, expect, it } from 'vitest';
import { lexBicep, parseBicepReferences } from './references.js';

describe('lexBicep', () => {
  it('strips line and block comments while preserving line numbers', () => {
    const tokens = lexBicep(
      "// module ignored './comment.bicep'\nmodule real './real.bicep' = {\n} /* module fake './block.bicep' */\n",
    );
    expect(tokens.filter((token) => token.type === 'word').map((token) => token.value)).toEqual([
      'module',
      'real',
    ]);
    const path = tokens.find((token) => token.type === 'string');
    expect(path).toMatchObject({ value: './real.bicep', line: 2, literal: true });
  });

  it('marks interpolated strings as non-literal and keeps escaped text', () => {
    const tokens = lexBicep("module x './${name}.bicep' = {}\nparam s = 'it\\'s'");
    const strings = tokens.filter((token) => token.type === 'string');
    expect(strings[0]).toMatchObject({ literal: false });
    expect(strings[1]).toMatchObject({ value: "it's", literal: true });
  });
});

describe('parseBicepReferences', () => {
  it('parses module, import, using, and load references', () => {
    const source = `
import { GlobalInputs } from './_types.bicep'
import * as Shared from './shared/types.bicep'
import '../common/side-effect.bicep'
module storage './modules/storage.bicep' = {
  name: 'storage'
}
var workbook = loadTextContent('./workbook.json')
var encoded = loadFileAsBase64('./binary.dat')
`;
    expect(parseBicepReferences(source)).toEqual([
      { kind: 'import', specifier: './_types.bicep', literal: true, line: 2 },
      { kind: 'import', specifier: './shared/types.bicep', literal: true, line: 3 },
      { kind: 'import', specifier: '../common/side-effect.bicep', literal: true, line: 4 },
      { kind: 'module', specifier: './modules/storage.bicep', literal: true, line: 5 },
      { kind: 'load', specifier: './workbook.json', literal: true, line: 8 },
      { kind: 'load', specifier: './binary.dat', literal: true, line: 9 },
    ]);
  });

  it('parses parameter using declarations and ignores using none', () => {
    expect(parseBicepReferences("using './main.bicep'\nparam a string\n")).toEqual([
      { kind: 'using', specifier: './main.bicep', literal: true, line: 1 },
    ]);
    expect(parseBicepReferences('using none\nparam a string\n')).toEqual([]);
  });

  it('does not parse references inside strings or comments', () => {
    const source = `
// module fake './comment.bicep' = {}
/* import { X } from './block.bicep' */
var message = 'module fake \\'./string.bicep\\' = {}'
var text = 'loadTextContent(\\'./also-fake.json\\')'
`;
    expect(parseBicepReferences(source)).toEqual([]);
  });

  it('records dynamic and interpolated load/import paths for conservative fallback', () => {
    expect(parseBicepReferences('var value = loadTextContent(dynamicPath)\n')).toEqual([
      { kind: 'load', specifier: '', literal: false, line: 1 },
    ]);
    expect(parseBicepReferences("var value = loadTextContent('./${name}.json')\n")).toEqual([
      { kind: 'load', specifier: './${name}.json', literal: false, line: 1 },
    ]);
    expect(parseBicepReferences("module x './${name}.bicep' = {}\n")).toEqual([
      { kind: 'module', specifier: './${name}.bicep', literal: false, line: 1 },
    ]);
  });

  it('handles multi-line imports and external references', () => {
    const source = `
import {
  GlobalInputs
  EnvironmentType
} from './_types.bicep'

module pinned 'br:registry.example.com/team/mod:1.2.3' = {}
module digest 'br:registry.example.com/team/mod@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef' = {}
`;
    const refs = parseBicepReferences(source);
    expect(refs).toEqual([
      { kind: 'import', specifier: './_types.bicep', literal: true, line: 5 },
      {
        kind: 'module',
        specifier: 'br:registry.example.com/team/mod:1.2.3',
        literal: true,
        line: 7,
      },
      {
        kind: 'module',
        specifier:
          'br:registry.example.com/team/mod@sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef',
        literal: true,
        line: 8,
      },
    ]);
  });
});
