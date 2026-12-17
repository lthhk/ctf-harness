/**
 * SSE transport + reconnecting stream client.
 *
 * The backend feeds `id: <seq>` frames (`event: run_event`, `data: {json}`)
 * and keeps the connection alive with SSE comments (`: heartbeat`), which are
 * NOT business events and must never reach the event log.
 *
 * Reconnect resumes with the `Last-Event-ID` header (and the equivalent
 * `?after_seq=` query parameter) so no event is skipped or duplicated.
 */
import type { RunEvent } from './client'

export type { RunEvent }

export interface SseHandlers {
  /** Last sequence number already delivered, or null for a fresh stream. */
  lastEventId: number | null
  onEvent(event: RunEvent): void
  onOpen(): void
  onError(error: Error): void
  onClose(): void
}

export interface SseConnection {
  close(): void
}

export interface SseTransport {
  connect(path: string, handlers: SseHandlers): SseConnection
}

export interface ParsedFrame {
  id: number | null
  event: string
  data: string
}

/**
 * Parse one raw SSE frame. Returns null for comments/heartbeats and for
 * frames without data (both are not business events).
 */
export function parseSseFrame(raw: string): ParsedFrame | null {
  const lines = raw.split(/\r?\n/)
  let id: number | null = null
  let event = 'message'
  const dataLines: string[] = []

  for (const line of lines) {
    if (!line) continue
    // A colon starts a comment — heartbeats live there and are ignored.
    if (line.startsWith(':')) continue
    const colon = line.indexOf(':')
    const field = colon === -1 ? line : line.slice(0, colon)
    let value = colon === -1 ? '' : line.slice(colon + 1)
    if (value.startsWith(' ')) value = value.slice(1)
    if (field === 'id') {
      const parsed = Number(value)
      id = Number.isFinite(parsed) ? parsed : null
    } else if (field === 'event') {
      event = value
    } else if (field === 'data') {
      dataLines.push(value)
    }
  }

  if (!dataLines.length) return null
  return { id, event, data: dataLines.join('\n') }
}

/** Turn a decoded SSE frame into a business event, or null when it is not one. */
export function frameToEvent(frame: ParsedFrame): RunEvent | null {
  if (frame.event !== 'run_event' && frame.event !== 'message') return null
  let payload: Record<string, unknown>
  try {
    payload = JSON.parse(frame.data) as Record<string, unknown>
  } catch {
    return null
  }
  const seq = Number(payload.seq ?? frame.id ?? NaN)
  if (!Number.isFinite(seq)) return null
  return {
    seq,
    event_type: String(payload.event_type ?? 'unknown'),
    level: String(payload.level ?? 'L1'),
    timestamp: String(payload.timestamp ?? ''),
    correlation_id: (payload.correlation_id as string | null) ?? null,
    call_state: (payload.call_state as string | null) ?? null,
    data: (payload.data as Record<string, unknown>) ?? {},
  }
}

type FetchLike = (input: string, init?: RequestInit) => Promise<Response>

/**
 * Default transport: `fetch` + a streaming body reader.
 *
 * `fetch` (unlike `EventSource`) lets us send the `Last-Event-ID` request
 * header, which is the resume mechanism the backend understands.
 */
export class FetchSseTransport implements SseTransport {
  private readonly baseUrl: string
  private readonly fetchImpl: FetchLike

  constructor(options: { baseUrl?: string; fetchImpl?: FetchLike } = {}) {
    this.baseUrl = options.baseUrl ?? '/api/v1'
    this.fetchImpl = options.fetchImpl ?? ((input, init) => globalThis.fetch(input, init))
  }

  connect(path: string, handlers: SseHandlers): SseConnection {
    const controller = new AbortController()
    const suffix = path.startsWith('/') ? path : `/${path}`
    const url = `${this.baseUrl}${suffix}?after_seq=${handlers.lastEventId ?? 0}`
    const headers: Record<string, string> = { Accept: 'text/event-stream' }
    if (handlers.lastEventId !== null && handlers.lastEventId !== undefined) {
      headers['Last-Event-ID'] = String(handlers.lastEventId)
    }

    const started = this.fetchImpl(url, {
      headers,
      signal: controller.signal,
    })
      .then(async (response) => {
        if (!response.ok || !response.body) {
          throw new Error(`stream failed with status ${response.status}`)
        }
        handlers.onOpen()
        await this.readFrames(response.body, handlers, controller.signal)
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted) return
        handlers.onError(error instanceof Error ? error : new Error(String(error)))
      })
      .finally(() => {
        if (!controller.signal.aborted) handlers.onClose()
      })

    // Avoid an unhandled rejection when the caller closes mid-flight.
    void started

    return {
      close: () => {
        controller.abort()
      },
    }
  }

  private async readFrames(
    body: ReadableStream<Uint8Array>,
    handlers: SseHandlers,
    signal: AbortSignal,
  ): Promise<void> {
    const reader = body.getReader()
    const decoder = new TextDecoder()
    let buffer = ''

    try {
      for (;;) {
        const { value, done } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })
        let boundary = findFrameBoundary(buffer)
        while (boundary) {
          const raw = buffer.slice(0, boundary.index)
          buffer = buffer.slice(boundary.index + boundary.length)
          const frame = parseSseFrame(raw)
          if (frame) {
            const event = frameToEvent(frame)
            if (event) handlers.onEvent(event)
          }
          boundary = findFrameBoundary(buffer)
        }
      }
    } finally {
      if (!signal.aborted) {
        try {
          reader.releaseLock()
        } catch {
          /* the reader may already be released */
        }
      } else {
        try {
          await reader.cancel()
        } catch {
          /* ignore */
        }
      }
    }
  }
}

function findFrameBoundary(buffer: string): { index: number; length: number } | null {
  const lf = buffer.indexOf('\n\n')
  const crlf = buffer.indexOf('\r\n\r\n')
  if (lf === -1 && crlf === -1) return null
  if (crlf !== -1 && (lf === -1 || crlf < lf)) return { index: crlf, length: 4 }
  return { index: lf, length: 2 }
}

export interface StreamClientOptions {
  /** API path of the run stream, e.g. `/runs/abc/stream`. */
  path: string
  transport: SseTransport
  onEvent(event: RunEvent): void
  onOpen?(): void
  onDisconnect?(reason: string): void
  onReconnect?(attempt: number): void
  reconnectDelayMs?: number
  maxReconnectDelayMs?: number
  /** Injected for deterministic tests. */
  setTimeoutImpl?: (fn: () => void, ms: number) => unknown
  clearTimeoutImpl?: (handle: unknown) => void
}

/**
 * A reconnecting subscription over one run's event stream.
 *
 * It owns the "last event id" cursor: every delivered event advances it and
 * every reconnect resumes from it, so the backend re-sends nothing that the
 * consumer has already seen.
 */
export class RunStreamClient {
  private readonly options: StreamClientOptions
  private connection: SseConnection | null = null
  private timer: unknown = null
  private closed = false
  private attempt = 0
  private pending = false
  private lastEventId: number | null = null

  constructor(options: StreamClientOptions) {
    this.options = options
  }

  get cursor(): number | null {
    return this.lastEventId
  }

  get isClosed(): boolean {
    return this.closed
  }

  start(lastEventId: number | null = null): void {
    this.closed = false
    this.lastEventId = lastEventId
    this.open()
  }

  /** Close the subscription. No reconnect is scheduled afterwards. */
  close(): void {
    this.closed = true
    this.pending = false
    this.clearTimer()
    if (this.connection) {
      const connection = this.connection
      this.connection = null
      connection.close()
    }
  }

  private open(): void {
    if (this.closed) return
    const handlers: SseHandlers = {
      lastEventId: this.lastEventId,
      onEvent: (event) => {
        if (this.closed) return
        if (this.lastEventId === null || event.seq > this.lastEventId) {
          this.lastEventId = event.seq
        }
        this.options.onEvent(event)
      },
      onOpen: () => {
        this.attempt = 0
        this.options.onOpen?.()
      },
      onError: (error) => {
        this.options.onDisconnect?.(error.message)
      },
      onClose: () => {
        if (this.closed) return
        this.options.onDisconnect?.('stream closed')
        this.scheduleReconnect()
      },
    }
    this.connection = this.options.transport.connect(this.options.path, handlers)
  }

  private scheduleReconnect(): void {
    if (this.closed || this.pending) return
    this.pending = true
    this.attempt += 1
    this.options.onReconnect?.(this.attempt)
    const base = this.options.reconnectDelayMs ?? 1000
    const max = this.options.maxReconnectDelayMs ?? 15000
    const delay = Math.min(max, base * 2 ** Math.min(this.attempt - 1, 4))
    const setTimer = this.options.setTimeoutImpl ?? ((fn, ms) => setTimeout(fn, ms))
    this.clearTimer()
    this.timer = setTimer(() => {
      this.timer = null
      this.pending = false
      this.open()
    }, delay)
  }

  private clearTimer(): void {
    if (this.timer === null) return
    const clearTimerImpl = this.options.clearTimeoutImpl ?? ((handle: unknown) => clearTimeout(handle as number))
    clearTimerImpl(this.timer)
    this.timer = null
  }
}
