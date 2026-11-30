import { useState, useEffect, useRef } from 'react'

export default function StepTransition({ stepKey, direction, children }) {
  const [animClass, setAnimClass] = useState('translate-x-0 opacity-100')
  const isFirstRender = useRef(true)
  const prevStepKey = useRef(stepKey)

  // Mientras el paso no cambia se pintan los hijos actuales en el mismo render.
  // Antes se copiaban a `display` en un efecto (un render tarde): el input
  // controlado recibía primero el valor viejo y luego el nuevo, y el cursor
  // saltaba al final al editar a mitad del campo. Durante la salida se sigue
  // pintando la última versión del paso anterior (`lastSettled`).
  const settled = prevStepKey.current === stepKey
  const lastSettled = useRef(children)
  if (settled) lastSettled.current = children

  useEffect(() => {
    if (isFirstRender.current) {
      isFirstRender.current = false
      prevStepKey.current = stepKey
      return
    }

    // Slide out current content
    const exitClass = direction === 'forward'
      ? '-translate-x-full opacity-0'
      : 'translate-x-full opacity-0'
    setAnimClass(exitClass)

    const timer1 = setTimeout(() => {
      prevStepKey.current = stepKey
      // Position new content offscreen on the opposite side
      const enterFrom = direction === 'forward'
        ? 'translate-x-full opacity-0'
        : '-translate-x-full opacity-0'
      setAnimClass(enterFrom)

      // Then slide it in
      requestAnimationFrame(() => {
        requestAnimationFrame(() => {
          setAnimClass('translate-x-0 opacity-100')
        })
      })
    }, 250)

    return () => clearTimeout(timer1)
  }, [stepKey])

  return (
    <div
      className={`transform transition-[transform,opacity] duration-300 ease-out ${animClass}`}
    >
      {settled ? children : lastSettled.current}
    </div>
  )
}
