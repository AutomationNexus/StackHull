/** What `useApi` hands a panel (WP-56): the last answer, its error, and a way to ask again. */
export type Query<T> = { data?: T; error?: string; reload: () => void }
