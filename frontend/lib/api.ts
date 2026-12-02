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

export class ApiError extends Error {
  constructor(
    public readonly status: number,
    message: string,
  ) {
    super(`HTTP ${status}: ${message}`);
    this.name = 'ApiError';
  }
}

const BASE_URL = (() => {
  const url = process.env.NEXT_PUBLIC_API_URL;
  if (!url) throw new Error('NEXT_PUBLIC_API_URL is not set');
  return url.replace(/\/$/, '');
})();

export async function listScans(): Promise<Scan[]> {
  const res = await fetch(`${BASE_URL}/scans`);
  if (!res.ok) throw new ApiError(res.status, res.statusText);
  return res.json() as Promise<Scan[]>;
}

export async function getIntegrity(id: string): Promise<IntegrityReport> {
  const res = await fetch(
    `${BASE_URL}/scans/${encodeURIComponent(id)}/integrity`,
  );
  if (!res.ok) throw new ApiError(res.status, res.statusText);
  return res.json() as Promise<IntegrityReport>;
}

export function volumeUrl(id: string): string {
  return `${BASE_URL}/scans/${encodeURIComponent(id)}/volume.nrrd`;
}

export function maskUrl(id: string): string {
  return `${BASE_URL}/scans/${encodeURIComponent(id)}/mask.nrrd`;
}
