const base = import.meta.env.BASE_URL.replace(/\/$/, '');

/** 網站放在 /twcb 底下，站內連結都要經過這裡 */
export const to = (path: string) => base + path;
