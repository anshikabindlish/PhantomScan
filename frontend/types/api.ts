export type ScanStatus = 'signed_ok' | 'signed_tampered' | 'unsigned';

export interface Scan {
  id: string;
  name: string;
  status: ScanStatus;
  slices: number;
}

export interface BoundingBox {
  i0: number;
  j0: number;
  k0: number;
  i1: number;
  j1: number;
  k1: number;
}

export interface AIResult {
  status: 'ok' | 'experimental' | 'off';
  score: number;
  box: BoundingBox | null;
}

export interface PhysicsResult {
  slice_scores: number[];
  suspicious_slices: number[];
}

export interface SealResult {
  checked_slices: number;
  tampered_slices: number[];
}

export interface IntegrityReport {
  scan_id: string;
  status: ScanStatus;
  seal: SealResult;
  physics: PhysicsResult;
  ai: AIResult;
  mask_url: string | null;
  report: string;
}
