export const E2E_FIXTURE_PORT = Number(
  process.env.E2E_FIXTURE_PORT ?? "3100"
);
export const FIXTURE_ORIGIN = `http://127.0.0.1:${E2E_FIXTURE_PORT}`;
