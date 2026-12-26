export type Json = null | boolean | number | string | Json[] | { [key: string]: Json };

export interface EventRequest {
  endpoint: string;
  eventType: string;
  payload: Json;
  idempotencyKey: string;
  signal?: AbortSignal;
}
export interface AcceptedEvent {
  id: string;
  status: string;
  credit_hold_expires_at?: string | null;
  [key: string]: unknown;
}
export class HookstrideError extends Error {
  readonly status: number;
  constructor(status: number);
}
export class Hookstride {
  constructor(options: { apiKey: string; baseUrl?: string; apiVersion?: "v1" | "v2"; fetch?: typeof globalThis.fetch });
  sendEvent(options: EventRequest): Promise<{ event: AcceptedEvent; created: boolean }>;
}
export interface SignatureOptions {
  body: Uint8Array;
  timestamp: string | null | undefined;
  signature: string | null | undefined;
  signingSecret: string;
  toleranceSeconds?: number;
  nowSeconds?: number;
}
export interface DeliveryEnvelope {
  id: string;
  type: string;
  created_at: string;
  data: Json;
}
export function verifySignature(options: SignatureOptions): boolean;
export function verifyDelivery(options: SignatureOptions & { webhookId: string | null | undefined }): DeliveryEnvelope | null;
