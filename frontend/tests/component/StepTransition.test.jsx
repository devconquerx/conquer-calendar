import { useState } from 'react'
import { render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import StepTransition from '../../src/components/form-engine/StepTransition'

/* Bug reportado: al corregir una letra a mitad del correo (o del teléfono, o de
   cualquier campo), se escribe la letra y el cursor salta al final. Pasa porque
   StepTransition pintaba una copia vieja de los hijos y la refrescaba en un
   efecto: el input controlado recibía primero el valor anterior y después el
   nuevo, y cada reasignación del value manda el cursor al final. */
function Harness() {
  const [value, setValue] = useState('ismaelprau@gmail.com')
  return (
    <StepTransition stepKey={1} direction="forward">
      <input aria-label="email" value={value} onChange={(e) => setValue(e.target.value)} />
    </StepTransition>
  )
}

test('editar a mitad del campo no manda el cursor al final', async () => {
  const user = userEvent.setup()
  render(<Harness />)
  const input = screen.getByLabelText('email')

  // Cursor justo antes de "@" y escribimos dos letras seguidas.
  const pos = input.value.indexOf('@')
  await user.click(input)
  input.setSelectionRange(pos, pos)
  await user.keyboard('xy')

  expect(input.value).toBe('ismaelprauxy@gmail.com')
  expect(input.selectionStart).toBe(pos + 2)
})
