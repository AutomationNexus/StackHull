import { render, screen } from '@testing-library/react'
import { Suspense } from 'react'
import { MemoryRouter } from 'react-router'
import { afterEach, beforeEach, expect, test, vi } from 'vitest'
import { ErrorBoundary } from '../components/ErrorBoundary'
import { lazyPage } from './lazyPage'

beforeEach(() => {
  // React and the boundary both report a caught error through console.error.
  vi.spyOn(console, 'error').mockImplementation(() => {})
})
afterEach(() => vi.restoreAllMocks())

const show = (page: ReturnType<typeof lazyPage>) => {
  const Page = page
  return render(
    <MemoryRouter>
      <ErrorBoundary>
        <Suspense fallback={<p>fallback</p>}><Page /></Suspense>
      </ErrorBoundary>
    </MemoryRouter>,
  )
}

test('lazyPage renders the named export of the loaded module, behind the fallback', async () => {
  show(lazyPage(() => Promise.resolve({ Hello: () => <p>hello page</p>, Other: () => <p>other page</p> }), 'Hello'))
  expect(screen.getByText('fallback')).toBeInTheDocument()
  expect(await screen.findByText('hello page')).toBeInTheDocument()
  expect(screen.queryByText('other page')).not.toBeInTheDocument()
  expect(screen.queryByText('fallback')).not.toBeInTheDocument()
})

test('lazyPage rethrows a missing export with a message that names it', async () => {
  // `as never` stands in for the type error a mistyped name is at build time; at run time it is this message.
  show(lazyPage(() => Promise.resolve({ Hello: () => <p>hello page</p> }), 'Missing' as never))
  expect(await screen.findByText('lazyPage: "Missing" is not exported by the loaded module')).toBeInTheDocument()
  expect(screen.getByRole('heading', { name: 'This page hit an error' })).toBeInTheDocument()
})

test('a stale tab whose page has a stylesheet gets the Reload prompt too (Vite rejects on the CSS first)', async () => {
  show(lazyPage(() => Promise.reject(new Error('Unable to preload CSS for http://127.0.0.1/assets/Shell-1a2b3c4d.css')), 'X' as never))
  expect(await screen.findByRole('heading', { name: 'This page could not be loaded.' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Reload' })).toBeInTheDocument()
  expect(screen.queryByRole('heading', { name: 'This page hit an error' })).not.toBeInTheDocument()
})

test('a load that rejects like a stale chunk reaches the boundary, not the fallback', async () => {
  show(lazyPage(() => Promise.reject(new TypeError('Failed to fetch dynamically imported module: /assets/X-1a2b3c4d.js')), 'X' as never))
  expect(await screen.findByRole('heading', { name: 'This page could not be loaded.' })).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Reload' })).toBeInTheDocument()
  expect(screen.queryByText('fallback')).not.toBeInTheDocument()
})
