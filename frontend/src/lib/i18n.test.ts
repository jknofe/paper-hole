import { expect, it } from 'vitest';
import { pickLanguage } from './i18n';

it('takes the first of German and English the browser prefers, else English', () => {
  expect(pickLanguage(['de-AT', 'en'])).toBe('de');
  expect(pickLanguage(['en-US', 'de'])).toBe('en');
  expect(pickLanguage(['fr-FR', 'DE'])).toBe('de');
  expect(pickLanguage(['fr-FR'])).toBe('en');
  expect(pickLanguage([])).toBe('en');
});
