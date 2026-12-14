const MINUTE = 60000;
const SLOTS = 30;

export default {
  fetch() {
    return new Response('Not found', { status: 404 });
  },
  async scheduled(controller, env) {
    const raw = env.PILOT_START_UTC;
    if (env.PILOT_ENABLED !== 'yes' || typeof raw !== 'string' ||
        !/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:00Z$/.test(raw)) return;
    const start = Date.parse(raw);
    if (!Number.isSafeInteger(start) || new Date(start).toISOString() !== raw.replace('Z', '.000Z')) return;
    const end = start + SLOTS * MINUTE;
    const slot = controller.scheduledTime;
    const now = Date.now();
    if (!Number.isSafeInteger(slot) || slot % MINUTE !== 0 || slot < start || slot >= end ||
        now < slot || now >= slot + MINUTE || now >= end) return;
    const reservation = await env.DB.prepare(
      `INSERT INTO pilot_slots (slot_ms, run_start_ms, started_ms, state)
       VALUES (?, ?, ?, 'RESERVED') ON CONFLICT(slot_ms) DO NOTHING`
    ).bind(slot, start, now).run();
    if (!reservation.success) throw new Error('Reservation failed');
    if (reservation.meta.changes === 0) return;
    if (reservation.meta.changes !== 1) throw new Error('Unexpected reservation count');
    const finish = Date.now();
    if (finish < now || finish >= end) return;
    const value = (slot / MINUTE) % 97;
    const result = await env.DB.prepare(
      `UPDATE pilot_slots SET state='DONE', finished_ms=?, synthetic_value=?
       WHERE slot_ms=? AND run_start_ms=? AND started_ms=? AND state='RESERVED'`
    ).bind(finish, value, slot, start, now).run();
    if (!result.success || result.meta.changes !== 1) throw new Error('Finalization failed');
  }
};
