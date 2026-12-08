/* WP-337(d): release notes are plain text: control characters are dropped, only https URLs become links, and a
   breaking change or migration reads as an alert while a plain warning stays amber. */
import { render, screen } from '@testing-library/react'
import { expect, test } from 'vitest'
import { NoteText } from './NoteText'

test('lines are paragraphs, a https URL is a link, and http is not', () => {
  const { container } = render(<NoteText note={{
    version: 'v1.8.1',
    text: 'Fixed a thing\nRead https://example.com/notes and http://example.com/plain',
  }} />)
  expect(screen.getByRole('region', { name: 'Release notes v1.8.1' })).toBeInTheDocument()
  expect(screen.getByRole('heading', { name: 'v1.8.1' })).toBeInTheDocument()
  const links = screen.getAllByRole('link')
  expect(links).toHaveLength(1)
  expect(links[0]).toHaveAttribute('href', 'https://example.com/notes')
  expect(container.textContent).toContain('http://example.com/plain')
})

test('a warning is amber and a breaking change or migration is an alert', () => {
  render(<NoteText note={{
    version: 'v2.0.0',
    text: 'Warning: read this\n**Breaking**: the API changed\n- Migration: run the tool',
  }} />)
  const notes = screen.getAllByRole('note')
  expect(notes[0]).toHaveClass('su-note-warn')
  expect(notes[1]).toHaveClass('su-note-alert')
  expect(notes[2]).toHaveClass('su-note-alert')
})

test('terminal control characters are stripped, not rendered', () => {
  const { container } = render(<NoteText note={{ version: 'v1', text: 'a\u001b[31mred\u0007b' }} />)
  expect(container.textContent).toContain('a[31mredb')
  // eslint-disable-next-line no-control-regex -- the assertion is that none of these characters survives
  expect(container.textContent).not.toMatch(/[\u0000-\u0008\u000b-\u001f\u007f-\u009f]/)
})
