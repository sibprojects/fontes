import { act, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError, addUrl, deleteDocument, listDocuments, retryDocument, uploadDocument } from '../api/client'
import type { DocumentOut } from '../api/types'
import { DocumentsPage, POLL_MS } from './DocumentsPage'

vi.mock('../api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../api/client')>()),
  listDocuments: vi.fn(),
  uploadDocument: vi.fn(),
  addUrl: vi.fn(),
  deleteDocument: vi.fn(),
  retryDocument: vi.fn(),
}))

const list = vi.mocked(listDocuments)

function doc(overrides: Partial<DocumentOut>): DocumentOut {
  return {
    id: 'd1',
    title: 'guide.md',
    source_type: 'markdown',
    status: 'ready',
    url: null,
    error: null,
    attempts: 1,
    max_attempts: 3,
    created_at: '2026-11-13T10:00:00Z',
    ...overrides,
  }
}

// applyAccept off: a person can still pick "All files" in the browser's file dialog.
function setup() {
  const user = userEvent.setup({ advanceTimers: vi.advanceTimersByTime, applyAccept: false })
  render(<DocumentsPage />)
  return user
}

beforeEach(() => {
  vi.useFakeTimers({ shouldAdvanceTime: true })
  vi.resetAllMocks()
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('DocumentsPage', () => {
  it('lists documents with status and retry count', async () => {
    list.mockResolvedValue([doc({ status: 'queued', attempts: 1 })])
    setup()
    expect(await screen.findByText('guide.md')).toBeInTheDocument()
    expect(screen.getByText('retry 1/3')).toBeInTheDocument()
  })

  it('links a URL document to its page', async () => {
    list.mockResolvedValue([doc({ title: 'Example', source_type: 'url', url: 'https://example.com/' })])
    setup()
    expect(await screen.findByRole('link', { name: 'Example' })).toHaveAttribute('href', 'https://example.com/')
  })

  it('shows the error of a failed document', async () => {
    list.mockResolvedValue([doc({ status: 'failed', error: 'Gave up after 3 attempts' })])
    setup()
    expect(await screen.findByText('failed')).toBeInTheDocument()
    expect(screen.getByText('Gave up after 3 attempts')).toBeInTheDocument()
  })

  it('polls while a document is processing and stops when ready', async () => {
    list
      .mockResolvedValueOnce([doc({ status: 'processing' })])
      .mockResolvedValue([doc({ status: 'ready' })])
    setup()
    expect(await screen.findByText('processing…')).toBeInTheDocument()
    expect(list).toHaveBeenCalledTimes(1)
    await act(() => vi.advanceTimersByTimeAsync(POLL_MS))
    expect(await screen.findByText('ready')).toBeInTheDocument()
    expect(list).toHaveBeenCalledTimes(2)
    await act(() => vi.advanceTimersByTimeAsync(POLL_MS * 3))
    expect(list).toHaveBeenCalledTimes(2)
  })

  it('keeps polling through a failed fetch and clears its error', async () => {
    list
      .mockResolvedValueOnce([doc({ status: 'processing' })])
      .mockRejectedValueOnce(new ApiError(502, 'HTTP 502'))
      .mockResolvedValue([doc({ status: 'ready' })])
    setup()
    expect(await screen.findByText('processing…')).toBeInTheDocument()
    await act(() => vi.advanceTimersByTimeAsync(POLL_MS))
    expect(await screen.findByRole('alert')).toHaveTextContent('HTTP 502')
    await act(() => vi.advanceTimersByTimeAsync(POLL_MS))
    expect(await screen.findByText('ready')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
    expect(list).toHaveBeenCalledTimes(3)
  })

  it('retries a failed first fetch', async () => {
    list.mockRejectedValueOnce(new ApiError(502, 'HTTP 502')).mockResolvedValue([doc({})])
    setup()
    expect(await screen.findByRole('alert')).toHaveTextContent('HTTP 502')
    await act(() => vi.advanceTimersByTimeAsync(POLL_MS))
    expect(await screen.findByText('guide.md')).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('accepts Word files and says so when empty', async () => {
    vi.mocked(listDocuments).mockResolvedValue([])
    setup()
    expect(screen.getByLabelText('File')).toHaveAttribute('accept', expect.stringContaining('.docx'))
    expect(await screen.findByText(/Upload a PDF, Word, Markdown or HTML file/)).toBeInTheDocument()
  })

  it('uploads the chosen file and refreshes', async () => {
    list.mockResolvedValueOnce([]).mockResolvedValue([doc({ status: 'queued', attempts: 0 })])
    vi.mocked(uploadDocument).mockResolvedValue(doc({}))
    const user = setup()
    await screen.findByText(/No documents yet/)
    const file = new File(['# Guide'], 'guide.md', { type: 'text/markdown' })
    await user.upload(screen.getByLabelText('File'), file)
    await user.click(screen.getByRole('button', { name: 'Upload' }))
    expect(uploadDocument).toHaveBeenCalledWith(file)
    expect(await screen.findByText('guide.md')).toBeInTheDocument()
  })

  it('adds a URL', async () => {
    list.mockResolvedValue([])
    vi.mocked(addUrl).mockResolvedValue(doc({}))
    const user = setup()
    await user.type(screen.getByLabelText('URL'), 'https://example.com')
    await user.click(screen.getByRole('button', { name: 'Add URL' }))
    expect(addUrl).toHaveBeenCalledWith('https://example.com')
    // The re-fetch runs in an effect after the next render, not inside the click.
    await waitFor(() => expect(list).toHaveBeenCalledTimes(2))
  })

  it('shows the API detail when an upload is rejected', async () => {
    list.mockResolvedValue([])
    vi.mocked(uploadDocument).mockRejectedValue(
      new ApiError(415, "Unsupported file type '.txt'; supported: .pdf, .md"),
    )
    const user = setup()
    await user.upload(screen.getByLabelText('File'), new File(['x'], 'notes.txt'))
    await user.click(screen.getByRole('button', { name: 'Upload' }))
    expect(await screen.findByRole('alert')).toHaveTextContent("Unsupported file type '.txt'")
  })

  it('keeps the chosen file when the upload fails', async () => {
    list.mockResolvedValue([])
    vi.mocked(uploadDocument).mockRejectedValueOnce(new ApiError(415, 'Unsupported file type')).mockResolvedValue(doc({}))
    const user = setup()
    const file = new File(['# Guide'], 'guide.md', { type: 'text/markdown' })
    await user.upload(screen.getByLabelText('File'), file)
    await user.click(screen.getByRole('button', { name: 'Upload' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Unsupported file type')
    const upload = screen.getByRole('button', { name: 'Upload' })
    expect(upload).toBeEnabled()
    await user.click(upload)
    expect(uploadDocument).toHaveBeenCalledTimes(2)
    expect(uploadDocument).toHaveBeenLastCalledWith(file)
  })

  it('keeps the URL when adding it fails', async () => {
    list.mockResolvedValue([])
    vi.mocked(addUrl).mockRejectedValue(new ApiError(422, 'Not a URL'))
    const user = setup()
    await user.type(screen.getByLabelText('URL'), 'https://example.com')
    await user.click(screen.getByRole('button', { name: 'Add URL' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Not a URL')
    expect(screen.getByLabelText('URL')).toHaveValue('https://example.com')
  })

  it('sends one upload for a double click', async () => {
    list.mockResolvedValue([])
    let finish!: () => void
    vi.mocked(uploadDocument).mockImplementation(
      () => new Promise((resolve) => (finish = () => resolve(doc({})))),
    )
    const user = setup()
    await user.upload(screen.getByLabelText('File'), new File(['# Guide'], 'guide.md'))
    await user.type(screen.getByLabelText('URL'), 'https://example.com')
    await user.dblClick(screen.getByRole('button', { name: 'Upload' }))
    expect(uploadDocument).toHaveBeenCalledTimes(1)
    expect(screen.getByRole('button', { name: 'Upload' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Add URL' })).toBeDisabled()
    // A file or URL picked now would be cleared without a word when the upload succeeds.
    expect(screen.getByLabelText('File')).toBeDisabled()
    expect(screen.getByLabelText('URL')).toBeDisabled()
    await act(async () => finish())
    expect(screen.getByRole('button', { name: 'Add URL' })).toBeEnabled()
  })

  it('shows a failed list fetch', async () => {
    list.mockRejectedValue(new ApiError(502, 'HTTP 502'))
    setup()
    expect(await screen.findByRole('alert')).toHaveTextContent('HTTP 502')
  })

  it('deletes after confirm', async () => {
    list.mockResolvedValueOnce([doc({})]).mockResolvedValue([])
    vi.mocked(deleteDocument).mockResolvedValue()
    vi.stubGlobal('confirm', vi.fn(() => true))
    const user = setup()
    const row = (await screen.findByText('guide.md')).closest('tr')!
    await user.click(within(row).getByRole('button', { name: 'Delete' }))
    expect(window.confirm).toHaveBeenCalledWith('Delete guide.md?')
    expect(deleteDocument).toHaveBeenCalledWith('d1')
    expect(await screen.findByText(/No documents yet/)).toBeInTheDocument()
  })

  it('does not delete when the confirm is cancelled', async () => {
    list.mockResolvedValue([doc({})])
    vi.stubGlobal('confirm', vi.fn(() => false))
    const user = setup()
    await user.click(await screen.findByRole('button', { name: 'Delete' }))
    expect(deleteDocument).not.toHaveBeenCalled()
  })

  it('offers Retry only on a failed document', async () => {
    list.mockResolvedValue([
      doc({ id: 'a', title: 'a.md', status: 'failed', error: 'boom' }),
      doc({ id: 'b', title: 'b.md', status: 'ready' }),
      doc({ id: 'c', title: 'c.md', status: 'queued' }),
      doc({ id: 'd', title: 'd.md', status: 'processing' }),
    ])
    setup()
    const failed = (await screen.findByText('a.md')).closest('tr')!
    expect(within(failed).getByRole('button', { name: 'Retry' })).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Retry' })).toHaveLength(1)
  })

  it('retry and delete buttons name their document for screen readers', async () => {
    list.mockResolvedValue([
      doc({ id: 'a', title: 'a.md', status: 'failed', error: 'boom' }),
      doc({ id: 'b', title: 'b.md' }),
    ])
    setup()
    await screen.findByText('a.md')
    expect(screen.getAllByRole('button', { name: 'Retry' })[0]).toHaveAccessibleDescription('a.md')
    const deletes = screen.getAllByRole('button', { name: 'Delete' })
    expect(deletes[0]).toHaveAccessibleDescription('a.md')
    expect(deletes[1]).toHaveAccessibleDescription('b.md')
  })

  it('retries a failed document, busy meanwhile, then reloads', async () => {
    list
      .mockResolvedValueOnce([doc({ status: 'failed', error: 'boom' })])
      .mockResolvedValue([doc({ status: 'queued', attempts: 0 })])
    let finish!: () => void
    vi.mocked(retryDocument).mockImplementation(
      () => new Promise((resolve) => (finish = () => resolve(doc({ status: 'queued' })))),
    )
    const user = setup()
    await user.click(await screen.findByRole('button', { name: 'Retry' }))
    expect(retryDocument).toHaveBeenCalledWith('d1')
    expect(screen.getByRole('button', { name: 'Retry' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Delete' })).toBeDisabled()
    await act(async () => finish())
    await waitFor(() => expect(list).toHaveBeenCalledTimes(2))
    expect(await screen.findByText('queued')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
  })

  it('shows the error when a retry is rejected', async () => {
    list.mockResolvedValue([doc({ status: 'failed', error: 'boom' })])
    vi.mocked(retryDocument).mockRejectedValue(new ApiError(409, 'Only a failed document can be retried'))
    const user = setup()
    await user.click(await screen.findByRole('button', { name: 'Retry' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('Only a failed document can be retried')
  })

  it('shows the empty state', async () => {
    list.mockResolvedValue([])
    setup()
    expect(
      await screen.findByText('No documents yet. Upload a PDF, Word, Markdown or HTML file, or add a URL.'),
    ).toBeInTheDocument()
  })

  it('readOnly hides upload, URL and delete', async () => {
    list.mockResolvedValue([doc({}), doc({ id: 'f', title: 'f.md', status: 'failed', error: 'boom' })])
    const { unmount } = render(<DocumentsPage readOnly />)
    expect(await screen.findByText('guide.md')).toBeInTheDocument()
    expect(screen.queryByLabelText('File')).not.toBeInTheDocument()
    expect(screen.queryByLabelText('URL')).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Upload' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Add URL' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Delete' })).not.toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Retry' })).not.toBeInTheDocument()
    unmount()
    list.mockResolvedValue([])
    render(<DocumentsPage readOnly />)
    expect(await screen.findByText('No documents yet.')).toBeInTheDocument()
  })
})
