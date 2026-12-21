import { describe, expect, it } from 'vitest';
import { toChronicleCreateDetails, toChronicleUpdatePayload } from './admin-payload-mappers';

describe('admin payload mappers', () => {
  it('omits blank age when creating a chronicle', () => {
    expect(toChronicleCreateDetails({ name: 'Theo', age: '' })).toEqual({});
  });

  it('includes age when creating a chronicle', () => {
    expect(toChronicleCreateDetails({ name: 'Theo', age: '1 year' })).toEqual({ age: '1 year' });
  });

  it('preserves the age field when updating a chronicle', () => {
    expect(toChronicleUpdatePayload({ name: 'Theo', age: '' })).toEqual({
      name: 'Theo',
      age: '',
    });
    expect(toChronicleUpdatePayload({ name: 'Theo', age: '2 years' })).toEqual({
      name: 'Theo',
      age: '2 years',
    });
  });
});
