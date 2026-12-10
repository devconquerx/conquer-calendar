/**
 * Pixel IDs por escuela para disparar eventos client-side.
 * Usado por pixelEvents.js. Los scripts base se cargan server-side en page.html.
 */

const PIXEL_IDS = {
  conquerblocks: {
    meta: '921361326426436',
    tiktok: 'CTMK2ORC77U1LI1DFAD0',
    ga4: 'G-LNCT8EQRDT',
    googleAds: {
      customerId: '6193039470',
      web: {
        lead: 'AW-725899560/pm2vCPak-oYYEKiykdoC',
        schedule: 'AW-725899560/gKcRCPmk-oYYEKiykdoC',
      },
      conversions: {
        lead: '7478637099',
        schedule: '7478385997',
      },
    },
  },
  conquerfinance: {
    meta: '1011283009921986',
    tiktok: 'D03U523C77U9QS83BBI0',
    ga4: 'G-9PGHQW52XM',
    googleAds: {
      customerId: '1192352539',
      web: {
        lead: 'AW-16625277654/95yLCNK41b0ZENa1xvc9',
        schedule: 'AW-16625277654/gk0KCP-Bz70ZENa1xvc9',
      },
      conversions: {
        lead: '7478395177',
        schedule: '7478652894',
      },
    },
  },
  conquerlanguages: {
    meta: '627205843180202',
    tiktok: 'CVIQE0JC77U02UO7SEC0',
    ga4: 'G-FJBW5107MW',
    googleAds: {
      customerId: '1164152552',
      web: {
        lead: 'AW-16956085244/6utiCPSeg7MaEPynpZU_',
        schedule: 'AW-16956085244/s185CPbzyr8aEPynpZU_',
      },
      conversions: {
        lead: '7478389619',
        schedule: '7478647338',
      },
    },
  },
  conquerlegal: {
    meta: '2428151880928158',
    googleAds: {
      web: {
        lead: 'AW-18262406754/mj06CLbW98McEOLsmIRE',
        schedule: 'AW-18262406754/Zw1RCLzW98McEOLsmIRE',
      },
    },
  },
}

// conquer-calendar usa 'conquer-blocks' (con guion) como escuela; funnels usa
// 'conquerblocks'. Normalizamos a la clave canónica sin guion.
const SCHOOL_ALIASES = {
  'conquer-blocks': 'conquerblocks',
  // Conquer AI comparte píxeles y cuenta de anuncios con Blocks: vive en su
  // dominio y es una línea suya, no una marca aparte.
  'conquer-ai': 'conquerblocks',
  'conquer-finance': 'conquerfinance',
  'conquer-languages': 'conquerlanguages',
  'conquer-legal': 'conquerlegal',
}

export function normalizeSchool(slug) {
  if (!slug) return ''
  const s = String(slug).trim().toLowerCase()
  return SCHOOL_ALIASES[s] || s
}

export function getPixelIds(schoolSlug) {
  return PIXEL_IDS[normalizeSchool(schoolSlug)] || null
}
