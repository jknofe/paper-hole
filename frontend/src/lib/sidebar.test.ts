import { describe, expect, it } from 'vitest';
import { deriveSpinnerView, type ActivityInput } from './sidebar';

const base: ActivityInput = {
  uploading: false,
  uploadDone: 0,
  uploadTotal: 0,
  uploadError: '',
  scanRunning: false,
  scanDone: 0,
  scanTotal: 0,
  scanError: null,
  emailRunning: false,
  emailError: null,
};

describe('deriveSpinnerView', () => {
  it('returns idle with rescan action when nothing is running', () => {
    expect(deriveSpinnerView(base)).toEqual({ state: 'idle', kind: 'idle', action: 'rescan' });
  });

  it('prioritizes uploading over scan and email sync', () => {
    expect(
      deriveSpinnerView({ ...base, uploading: true, scanRunning: true, emailRunning: true }),
    ).toEqual({ state: 'busy', kind: 'upload', action: 'none' });
  });

  it('shows scan busy state with no click action', () => {
    expect(deriveSpinnerView({ ...base, scanRunning: true, emailRunning: true })).toEqual({
      state: 'busy',
      kind: 'scan',
      action: 'none',
    });
  });

  it('shows email sync busy state and opens mail log on click', () => {
    expect(deriveSpinnerView({ ...base, emailRunning: true })).toEqual({
      state: 'busy',
      kind: 'email',
      action: 'open-mail',
    });
  });

  it('shows error state and allows rescan when any error is present', () => {
    expect(deriveSpinnerView({ ...base, uploadError: 'failed' })).toEqual({
      state: 'error',
      kind: 'error',
      action: 'rescan',
    });
    expect(deriveSpinnerView({ ...base, scanError: 'folders' })).toEqual({
      state: 'error',
      kind: 'error',
      action: 'rescan',
    });
    expect(deriveSpinnerView({ ...base, emailError: 'IMAP failed' })).toEqual({
      state: 'error',
      kind: 'error',
      action: 'rescan',
    });
  });
});
