/** Pure status helpers for the 4-item lower sidebar action bar. */

export type ModalSection = 'mail' | 'vault';

export interface ActivityInput {
  uploading: boolean;
  uploadDone: number;
  uploadTotal: number;
  uploadError: string;
  scanRunning: boolean;
  scanDone: number;
  scanTotal: number;
  scanError: string | null;
  emailRunning: boolean;
  emailError: string | null;
}

export interface SpinnerView {
  state: 'busy' | 'error' | 'idle';
  kind: 'upload' | 'scan' | 'email' | 'error' | 'idle';
  action: 'none' | 'open-mail' | 'rescan';
}

export function deriveSpinnerView(input: ActivityInput): SpinnerView {
  if (input.uploading) {
    return { state: 'busy', kind: 'upload', action: 'none' };
  }
  if (input.scanRunning) {
    return { state: 'busy', kind: 'scan', action: 'none' };
  }
  if (input.emailRunning) {
    return { state: 'busy', kind: 'email', action: 'open-mail' };
  }
  if (input.uploadError || input.scanError || input.emailError) {
    return { state: 'error', kind: 'error', action: 'rescan' };
  }
  return { state: 'idle', kind: 'idle', action: 'rescan' };
}
