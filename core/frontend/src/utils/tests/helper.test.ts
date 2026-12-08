import { describe, it, expect } from 'vitest';
import { toTitleCase } from '../helper';

describe('toTitleCase', () => {
  it('capitalizes the first letter of each word', () => {
    expect(toTitleCase('hello world')).toBe('Hello World');
  });

  it('lowercases the rest of each word before capitalizing', () => {
    expect(toTitleCase('hELLO WORLD')).toBe('Hello World');
  });

  it('handles a single word', () => {
    expect(toTitleCase('test')).toBe('Test');
  });

  it('handles an empty string', () => {
    expect(toTitleCase('')).toBe('');
  });

  it('handles multiple spaces between words by preserving split segments', () => {
    expect(toTitleCase('foo  bar')).toBe('Foo  Bar');
  });
});
