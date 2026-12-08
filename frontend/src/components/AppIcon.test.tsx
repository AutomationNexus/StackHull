import { fireEvent, render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { AppIcon } from './AppIcon'

test('shows the served icon only when the payload says there is one', () => {
  const { container } = render(<AppIcon id="heimdall" name="Heimdall" hasIcon />)
  const img = container.querySelector('img')
  expect(img).toHaveAttribute('src', '/api/apps/heimdall/icon')
  expect(img).toHaveAttribute('alt', '')
})

test('draws a lettered placeholder without an icon', () => {
  const { container } = render(<AppIcon id="heimdall" name="Heimdall" hasIcon={false} />)
  expect(container.querySelector('img')).toBeNull()
  expect(screen.getByText('H')).toBeInTheDocument()
})

test('falls back to the placeholder when the image fails to load', () => {
  const { container } = render(<AppIcon id="radarr" name="Radarr" hasIcon />)
  fireEvent.error(container.querySelector('img') as HTMLImageElement)
  expect(container.querySelector('img')).toBeNull()
  expect(screen.getByText('R')).toBeInTheDocument()
})
