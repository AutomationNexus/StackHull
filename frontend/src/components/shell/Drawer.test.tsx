import { screen, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { stubFetch } from '../../test/helpers'
import { renderAt } from '../../test/render'
import { Drawer } from './Drawer'

beforeEach(() => { stubFetch({}) })
afterEach(() => vi.unstubAllGlobals())

// How it closes is tested in AppShell.test.tsx, where the menu button and the pages are.
test('the drawer is a named dialog with the brand and the main menu', () => {
  renderAt(<Drawer fleet={false} onClose={vi.fn()} onNavigate={vi.fn()} />, '/')
  const drawer = screen.getByRole('dialog', { name: 'Menu' })
  expect(drawer.querySelector('svg.brand-mark')).not.toBeNull()
  expect(within(drawer).getByText('StackHull')).toBeInTheDocument()
  expect(within(drawer).getByRole('navigation', { name: 'StackHull main' })).toBeInTheDocument()
})
