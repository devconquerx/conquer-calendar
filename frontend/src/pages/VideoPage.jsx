import { useState, useCallback, useEffect, useMemo } from 'react'
import VideoPlayer from '../components/vsl/VideoPlayer'
import AgendarButton from '../components/vsl/AgendarButton'
import { getTheme, useVariantTheme } from '../themes'
import { useVideoVariant } from '../lib/formVariantContext'
import { videoUrlsForVariant } from '../lib/formVariant'
import { CB_CARD_SHADOW, PAPER_TILE } from '../themes/conquerblocks'
import { sendVideoProgressToBackend } from '../api'
import { safeHtml } from '../lib/sanitize'
import { useRouter } from '../lib/router'
import LabVideoPage from '../components/lab/LabVideoPage'
import { isLabRequested } from '../themes/lab'

/* Página de video (VSL) standalone — entre la landing de lead y el StepForm.
   Muestra el video (autoplay muted + overlays), revela el botón al alcanzar el
   buttonPercent y, al pulsarlo, redirige al StepForm conservando el query string
   (name/email/phone/event_id/journey_id que vienen de la landing). */
export default function VideoPage({ school, region, formConfig, videoUrls, buttonPercent, nextUrl, search, funnelSlug = '' }) {
  const router = useRouter()
  const preview = !!formConfig?.editorPreview
  const [showButton, setShowButton] = useState(preview)
  // A/B del footer del vídeo (Blocks EU/LATAM/US y Finance EU/LATAM). Se asigna
  // aquí —no en el root— para que solo entre en el test quien ve esta página;
  // el StepForm la lee después y la cuelga de la prellamada.
  const { hideFooter, variant: videoVariant, experiment: videoExperiment } = useVideoVariant(preview ? '' : funnelSlug)

  const baseTheme = getTheme(school?.slug)
  // Rediseño por página: un tema puede pedir que SOLO su página de vídeo use el
  // sistema paperboard (hoy: Finance, que toma prestados los tokens de Legal
  // vía `videoPaper`) sin cambiar de sistema en el resto de etapas del funnel.
  // Encima va la variante A/B de diseño (el fondo blanco), que sí cubre el
  // funnel entero.
  const theme = useVariantTheme(useMemo(
    () => (!baseTheme.paperboard && baseTheme.videoVariant === 'paperboard'
      ? { ...baseTheme, ...baseTheme.videoPaper, paperboard: true, hexboard: false }
      : baseTheme),
    [baseTheme]
  ))
  const isPaper = !!theme.paperboard
  const assets = theme.assets

  const video = formConfig?.video || {}
  /* Con un A/B de vídeo (Legal EU-2) la rama elige la VSL; hasta conocerla
     no hay URL y el reproductor no monta. */
  const urls = videoExperiment?.altVideoVariant
    ? (videoUrlsForVariant(videoExperiment, videoVariant, video) || [])
    : (videoUrls && videoUrls.length ? videoUrls : (video.videoUrls || []))
  /* Porcentaje del vídeo a partir del cual aparece el CTA. Ojo con el `??`: `0`
     —"desde el primer segundo"— es un valor legítimo, y con `||` se tomaba por
     ausente y caía al 75 por defecto, así que era imposible de configurar. */
  const pctConfig = buttonPercent ?? video.buttonPercent
  const pct = typeof pctConfig === 'number' ? pctConfig : 75
  // Barra de reproducción completa (progreso, tiempos, retroceder). Por defecto
  // NO: una VSL se ve entera o no se ve. Se enciende por funnel desde la BD
  // (`config.video.showControls`) para los vídeos que no son una VSL.
  const conControles = !!video.showControls
  /* Texto y destino del CTA, configurables por funnel. Sin `buttonUrl` el botón
     lleva al StepForm, que es lo que hacen todos los funnels; con él, se va a
     donde diga la config y el recorrido termina ahí (no hay prellamada ni
     reserva detrás). Sin `buttonText`, el rótulo de siempre. */
  const ctaUrl = video.buttonUrl || ''
  const landing = formConfig?.landing || formConfig?.welcome || {}

  // Email para el tracking de progreso (viene como query param desde la landing).
  // `search` lo inyecta el entry SSR; en CSR cae a window.location.search.
  const initialSearch = search ?? (typeof window !== 'undefined' ? window.location.search : '')
  const email = useMemo(
    () => new URLSearchParams(initialSearch).get('email') || '',
    [initialSearch]
  )

  const handleShowButton = useCallback(() => setShowButton(true), [])

  /* Con el umbral en 0 el CTA no espera al vídeo. Si se dejara al gate del
     reproductor tardaría en salir lo que tarde en llegar el primer
     `timeupdate`, que con un manifiesto HLS de tres horas son varios segundos
     de botón ausente. */
  useEffect(() => {
    if (pct <= 0) setShowButton(true)
  }, [pct])

  const handleProgress = useCallback(
    (percent) => {
      // Una sola llamada: el backend guarda el %, lo reenvía al CRM en los hitos
      // y escribe el campo por marca+región en ActiveCampaign en cada tramo.
      // Antes había un segundo POST desde aquí a video-progress-tracker.php
      // (crm-test); ese trabajo lo hace ahora el servidor.
      sendVideoProgressToBackend({ email, percent, school: school?.slug, region })
    },
    [email, school, region]
  )

  // Siguiente etapa: el StepForm. Conserva el query string actual (prefill +
  // tracking). En la SPA navega con pushState; fuera de ella, recarga completa.
  const goToStepForm = useCallback(() => {
    if (preview) return
    const search = window.location.search || ''
    /* Destino externo (`config.video.buttonUrl`): se abre en una pestaña nueva
       para no sacar a nadie del vídeo —puede volver a la pestaña de atrás y
       seguir donde lo dejó— y se va tal cual, sin pegarle el query string del
       funnel: esas URLs traen sus propios parámetros y añadirles los nuestros
       es pedirle problemas a quien esté al otro lado.

       `noopener` porque la página destino no tiene por qué poder tocar la
       nuestra por `window.opener`. Si el navegador bloquea la pestaña (algún
       bloqueador agresivo devuelve null), se navega en la misma antes que
       dejar el botón sin hacer nada. */
    if (ctaUrl) {
      const nueva = window.open(ctaUrl, '_blank', 'noopener')
      if (!nueva) window.location.href = ctaUrl
      return
    }
    if (router) {
      router.navigate('stepform', { search })
      return
    }
    window.location.href = `${nextUrl}${search}`
  }, [router, nextUrl, ctaUrl, preview])

  // Rediseño Conquer Lab: solo con `?diseno=lab` (la landing lo arrastra en el
  // query al navegar aquí) y si la marca trae su bloque `lab`. Los overlays y
  // el CTA del reproductor reconocen `design: 'lab'`; el aro del overlay de
  // "ya habías empezado" toma sus colores de `accent.buttonGradient`.
  if (baseTheme.lab && isLabRequested(initialSearch)) {
    const c = baseTheme.lab.colors
    const labTheme = {
      ...baseTheme,
      design: 'lab',
      accent: { ...baseTheme.accent, buttonGradient: `linear-gradient(90deg, ${c.start}, ${c.middle}, ${c.end})` },
    }
    return (
      <LabVideoPage
        theme={labTheme}
        video={video}
        urls={urls}
        pct={pct}
        showButton={showButton}
        onShowButton={handleShowButton}
        onProgress={handleProgress}
        goToStepForm={goToStepForm}
        school={school}
        hideFooter={hideFooter}
      />
    )
  }

  if (isPaper) {
    return (
      <PaperboardVideoPage
        preview={preview}
        assets={assets}
        video={video}
        urls={urls}
        pct={pct}
        showButton={showButton}
        onShowButton={handleShowButton}
        onProgress={handleProgress}
        goToStepForm={goToStepForm}
        theme={theme}
        school={school}
        hideFooter={hideFooter}
      />
    )
  }

  if (theme.hexboard) {
    return (
      <HexVideoPage
        assets={assets}
        video={video}
        urls={urls}
        pct={pct}
        showButton={showButton}
        onShowButton={handleShowButton}
        onProgress={handleProgress}
        goToStepForm={goToStepForm}
        theme={theme}
        school={school}
      />
    )
  }

  return (
    <div className="min-h-screen overflow-x-hidden relative flex flex-col bg-[#0A0A0A] text-white">
      <main className="relative z-10 flex-1 w-full max-w-[920px] mx-auto px-5 flex flex-col">
        {/* Logo */}
        {assets?.logo && (
          <div className="py-4 flex justify-center">
            <img src={assets.logo} alt={school?.slug || ''} className="h-9 w-auto" />
          </div>
        )}

        {/* Titular (de la landing, si existe) */}
        {(landing.subtitle || landing.title) && (
          <div className="text-center mb-5 animate-fade-in">
            {landing.subtitle && (
              <p className="text-sm font-medium uppercase tracking-wide mb-2 text-orange-400">
                {landing.subtitle}
              </p>
            )}
            {landing.title && (
              <h1
                className="max-w-[760px] mx-auto text-xl md:text-2xl font-medium leading-[1.15] text-white"
                dangerouslySetInnerHTML={safeHtml(landing.title)}
              />
            )}
          </div>
        )}

        {/* Reproductor */}
        <div className="animate-fade-in">
          <VideoPlayer
            videoUrls={urls}
            buttonPercent={pct}
            showControls={conControles}
            onAgendarClick={goToStepForm}
            onShowButton={handleShowButton}
            onProgress={handleProgress}
            theme={theme}
          />
        </div>

        {/* Botón CTA — aparece al alcanzar el buttonPercent */}
        {showButton && <AgendarButton theme={theme} onClick={goToStepForm} text={video.buttonText || undefined} />}
      </main>

      <div className="py-10" />
    </div>
  )
}

/* ═══ VSL hexboard (Finance) — réplica 1:1 de conquerfinance.com/video-clase-latam ═══
   Medida en vivo contra producción (1440 / 768 / 390):
   body #333 Inter · navbar 70px (75 móvil) con borde #4f4f4f y logo 180×19 ·
   kicker Oswald 700 24px/lh20 (19px móvil) #345bb8, mt 30 (20 móvil), pb 20 ·
   H1 Poppins 300 blanca — 30px desktop / 36px tablet / 20px móvil, lh 1.15,
   pb 20 · player de 940px (95% móvil) con glow rgba(127,193,255,.28) a +10px
   (0 en móvil) · CTA con mt 2rem / mb 3rem · sin footer visible. */
function HexVideoPage({ assets, video, urls, pct, showButton, onShowButton, onProgress, goToStepForm, theme, school }) {
  const v = theme.video || {}
  const subtitle = video.subtitle || v.subtitle || '· VÍDEO DE 15 MINUTOS ·'
  const title = video.title || v.title || ''
  const glow = v.glow || '0 2px 20px 6px rgba(127,193,255,0.28)'
  const headerLogo = assets.logoInverted || assets.logo

  return (
    <div
      className="min-h-[100dvh] overflow-x-hidden relative flex flex-col text-white"
      style={{ backgroundColor: v.pageBg || '#333333', fontFamily: 'Inter, sans-serif' }}
    >
      {/* Navbar: transparente con borde inferior, logo 180px centrado */}
      <header
        className="h-[75px] md:h-[70px] flex items-center justify-center border-b"
        style={{ borderColor: v.navBorder || '#4f4f4f' }}
      >
        <img src={headerLogo} alt={school?.slug || ''} className="w-[180px] h-auto" />
      </header>

      <main className="relative z-10 flex-1 w-full flex flex-col">
        {/* Kicker + titular */}
        <div className="text-center mt-[20px] md:mt-[30px]">
          <p
            className="text-[19px] sm:text-[24px] font-bold leading-[20px] pb-[20px]"
            style={{ fontFamily: 'Oswald, sans-serif', color: v.kickerColor || '#345bb8' }}
          >
            {subtitle}
          </p>
          <h1
            className="max-w-[960px] mx-auto px-5 text-[20px] md:text-[36px] lg:text-[30px] font-light leading-[1.15] pb-[20px] text-white [&_strong]:font-bold"
            style={{ fontFamily: 'Poppins, sans-serif' }}
            dangerouslySetInnerHTML={safeHtml(title)}
          />
        </div>

        {/* Reproductor con glow azul (940px, 95% en móvil, +10px en desktop) */}
        <div className="w-[95%] md:w-full max-w-[940px] mx-auto md:mt-[10px]" style={{ boxShadow: glow }}>
          <VideoPlayer
            videoUrls={urls}
            buttonPercent={pct}
            showControls={!!video.showControls}
            onAgendarClick={goToStepForm}
            onShowButton={onShowButton}
            onProgress={onProgress}
            theme={theme}
          />
        </div>

        {/* Botón CTA — aparece al alcanzar el buttonPercent */}
        {showButton && <AgendarButton theme={theme} onClick={goToStepForm} text={video.buttonText || undefined} />}
      </main>
    </div>
  )
}


/* ═══ VSL paperboard (Blocks / Legal) — réplica de producción ═══
   Renderer compartido dirigido por tokens del tema (`theme.video` + `accent`):
   cabecera clara (paperboard #FAFAFA) con logo, badge pill y H1; transición de
   papel rasgado hacia una zona negra con retícula (grid) donde vive el video
   con glow de marca y el CTA pixelado; cierre con otra transición rasgada y
   footer claro con logo y píxeles decorativos. El acento (naranja Blocks / azul
   Legal) y los textos salen del tema; `config['video']` puede sobreescribirlos. */
function PaperboardVideoPage({ assets, video, urls, pct, showButton, onShowButton, onProgress, goToStepForm, theme, school, hideFooter = false, preview }) {
  const v = theme.video || {}
  // Textos del hero: prioridad a config['video'], luego tokens del tema.
  const subtitle = video.subtitle || v.subtitle || 'Vídeo'
  const title = video.title || v.title || ''
  const badgeColor = v.badgeColor || '#0f172a'
  const titleColor = v.titleColor || '#0f172a'
  const titleSize = v.titleSize || 'text-2xl md:text-[32px]'
  const glow = v.glow || '0 2px 20px 6px rgba(127,193,255,0.28)'
  const headerLogoWidth = v.headerLogoWidth || '125px'
  const headerLogoWidthMobile = v.headerLogoWidthMobile || headerLogoWidth
  const footerLogoWidth = v.footerLogoWidth || '280px'
  const footerLogo = assets.footerLogo || assets.logo

  // Fondo claro de cabecera/footer: #FAFAFA + velo blanco 40% sobre paperboard.
  // En la variante de fondo blanco del A/B no hay textura: blanco liso.
  const paperTexture = assets.paperboardTexture
  // El PNG del rasgado es papel crema macizo, así que sobre fondo blanco se
  // marcaba un escalón de color. Subirle el brillo lo satura a blanco puro y
  // conserva intacto el alfa del borde rasgado (probado en el navegador).
  const tornFilter = paperTexture ? '' : ' brightness-125'
  const paperStyle = paperTexture
    ? {
        backgroundColor: '#FAFAFA',
        backgroundImage: `linear-gradient(rgba(255,255,255,0.4), rgba(255,255,255,0.4)), url(${paperTexture})`,
        backgroundSize: PAPER_TILE,
      }
    : { backgroundColor: '#FFFFFF' }
  // Badge pill: textura paperboard con velo blanco 60% + sombra en capas.
  const tagStyle = paperTexture
    ? {
        backgroundImage: `linear-gradient(rgba(255,255,255,0.6), rgba(255,255,255,0.6)), url(${paperTexture})`,
        backgroundSize: PAPER_TILE,
        boxShadow: CB_CARD_SHADOW,
      }
    : { backgroundColor: '#FFFFFF', boxShadow: CB_CARD_SHADOW }
  // Zona oscura: negro + velo negro 15% sobre la retícula. `fixed` hace que la
  // retícula sea UN único fondo anclado al viewport, así las transiciones rasgadas
  // (transparentes) muestran exactamente la misma retícula que el resto de la zona
  // oscura, sin banda negra ni costuras (igual que producción, que pone la retícula
  // en el body y deja transparentes las secciones).
  const darkStyle = {
    backgroundColor: '#000',
    backgroundImage: `linear-gradient(rgba(0,0,0,0.15), rgba(0,0,0,0.15)), url(${assets.gridBackground})`,
    backgroundAttachment: 'fixed',
  }

  return (
    <div className="min-h-[100dvh] overflow-x-hidden relative flex flex-col font-funnel">
      {/* ── Cabecera clara ── */}
      <header className="relative" style={paperStyle}>
        {/* Píxeles decorativos laterales */}
        {assets.pixels?.deco2 && (
          <>
            <img src={assets.pixels.deco2} alt="" aria-hidden="true" className="hidden md:block absolute left-0 top-[25px] w-[150px] pointer-events-none select-none" />
            <img src={assets.pixels.deco2} alt="" aria-hidden="true" className="hidden md:block absolute right-0 top-[101px] w-[150px] pointer-events-none select-none" />
          </>
        )}
        <div className="relative max-w-[1024px] mx-auto px-5 lg:px-0 pt-4">
          {/* Logo vertical */}
          <div className="py-2 md:py-4 flex justify-center">
            <img
              src={assets.logo}
              alt={school?.slug || ''}
              className="h-auto w-[var(--logo-w-m)] md:w-[var(--logo-w)]"
              style={{ '--logo-w-m': headerLogoWidthMobile, '--logo-w': headerLogoWidth }}
            />
          </div>
          <div className="flex flex-col items-center gap-5 mb-4 mt-1.5 md:mt-0">
            {/* Badge pill — producción usa la fuente geométrica "Termina" y un
                triángulo ▶ sólido inline. Replicamos con Montserrat (la más cercana
                disponible) y el carácter ▶ a tamaño ligeramente menor que el texto. */}
            <div
              className="inline-flex items-center gap-2 rounded-full border px-4 py-1 text-sm font-medium"
              style={{ ...tagStyle, fontFamily: 'Montserrat, sans-serif', borderColor: badgeColor, color: badgeColor }}
            >
              <span className="text-[11px] leading-none">▶</span>
              {subtitle}
            </div>
            {/* Titular */}
            <h1
              className={`max-w-[1024px] mx-auto text-center ${titleSize} font-semibold leading-[1.1] [&_strong]:font-semibold`}
              style={{ color: titleColor }}
              dangerouslySetInnerHTML={safeHtml(title)}
            />
          </div>
        </div>
      </header>

      {/* ── Zona oscura: retícula continua que cubre las dos transiciones rasgadas
            y el contenido. Los wrappers de rasgado son TRANSPARENTES, así muestran
            esta misma retícula y no aparece ninguna banda/línea negra. ── */}
      <div className="flex-1 relative flex flex-col" style={darkStyle}>
        {/* Transición cabecera → zona oscura. El PNG es papel crema con borde
            rasgado; rotado 180° queda crema arriba (sigue a la cabecera) y el
            rasgado abajo. Lo transparente bajo el rasgado deja ver la retícula. */}
        {assets.tornTransition && (
          <div className="relative z-10 -mt-[5px] overflow-hidden pointer-events-none select-none">
            <img
              src={assets.tornTransition}
              alt=""
              aria-hidden="true"
              className={`block w-full rotate-180${tornFilter}`}
            />
          </div>
        )}

        <main className="relative flex-1">
          <div className="max-w-[1064px] mx-auto px-5 md:px-5 pt-6 pb-4">
            <div
              className="animate-fade-in"
              style={{ boxShadow: glow }}
            >
              {preview ? (
                <div className="aspect-video bg-black flex items-center justify-center text-white">▶ Vídeo</div>
              ) : <VideoPlayer
                videoUrls={urls}
                buttonPercent={pct}
                showControls={!!video.showControls}
                onAgendarClick={goToStepForm}
                onShowButton={onShowButton}
                onProgress={onProgress}
                theme={theme}
              />}
            </div>

            {/* Botón CTA — aparece al alcanzar el buttonPercent */}
            {showButton && <AgendarButton theme={theme} onClick={goToStepForm} text={video.buttonText || undefined} />}
          </div>
        </main>

        {/* Transición zona oscura → footer. Sin rotar: rasgado arriba (lo
            transparente deja ver la retícula) y papel crema abajo.
            En la variante de test del A/B no hay footer al que transicionar: la
            zona oscura llega hasta el final, así que el rasgado sobra. */}
        {!hideFooter && (
        <div className="relative">
          {/* Píxel que asoma sobre el borde rasgado (solo el cuadrado superior). */}
          {assets.pixels?.sm7 && (
            <img src={assets.pixels.sm7} alt="" aria-hidden="true" className="hidden md:block absolute -top-[14px] left-[150px] w-[150px] z-0 pointer-events-none select-none" />
          )}
          {assets.tornTransition && (
            <div className="relative z-10 -mb-[1px] overflow-hidden pointer-events-none select-none">
              <img
                src={assets.tornTransition}
                alt=""
                aria-hidden="true"
                className={`block w-full${tornFilter}`}
              />
            </div>
          )}
        </div>
        )}
      </div>

      {/* ── Footer claro ── */}
      {/* `isolate` acota los z-index de las capas al footer. Réplica del orden de
          producción: fondo crema → píxel izq (oculto, solo asoma arriba) → velo
          crema → píxel der (visible) → logo (encima, limpio).
          La variante de test del A/B lo quita entero: la página termina en la
          zona oscura del vídeo. */}
      {!hideFooter && (
      <footer className="relative isolate" style={paperStyle}>
        {/* Píxel izquierdo (móvil): queda DETRÁS del velo crema, así solo asoma por
            encima del footer sobre la transición — igual que producción (z-index bajo). */}
        {assets.pixels?.sm7 && (
          <img src={assets.pixels.sm7} alt="" aria-hidden="true" className="md:hidden absolute -top-[20px] left-6 w-[100px] z-0 pointer-events-none select-none" />
        )}
        {/* Velo crema (solo móvil): cubre el píxel izquierdo dentro del footer; la
            parte que sobresale por arriba queda visible. */}
        <div className="md:hidden absolute inset-0 z-[1]" style={paperStyle} />
        {/* Píxel derecho: por ENCIMA del velo, visible a la derecha del logo
            (producción). En desktop conserva su posición original arriba a la dcha. */}
        {assets.pixels?.lg8 && (
          <img src={assets.pixels.lg8} alt="" aria-hidden="true" className="absolute -top-[12px] right-4 w-[75px] z-[2] md:top-[13px] md:right-[15px] md:w-[100px] pointer-events-none select-none" />
        )}
        {/* z-10: el logo va SIEMPRE por encima de los píxeles decorativos.
            En la variante de test del A/B el bloque se queda (misma altura de
            franja y mismos píxeles) pero sin las dos imágenes del logo. */}
        <div className="relative z-10 py-8 flex justify-center">
          {/* Móvil: logo vertical compacto (125px), igual que producción. */}
          <img src={assets.logo} alt={school?.slug || ''} className="md:hidden h-auto w-[125px]" />
          {/* Desktop: logo de footer a tamaño completo (sin cambios). */}
          <img src={footerLogo} alt={school?.slug || ''} className="hidden md:block h-auto" style={{ width: footerLogoWidth }} />
        </div>
      </footer>
      )}
    </div>
  )
}
