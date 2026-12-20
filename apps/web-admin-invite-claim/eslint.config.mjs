import playwright from 'eslint-plugin-playwright';
import baseConfig from '../../eslint.config.mjs';

const eslintConfig = [
  ...baseConfig,
  {
    ...playwright.configs['flat/recommended'],
    files: ['e2e/**/*.{ts,mts,js,mjs}'],
  },
];

export default eslintConfig;
