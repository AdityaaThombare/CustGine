import { useState, useEffect } from 'react'

/**
 * useDebounce — delays updating a value until after `delay` ms of inactivity.
 *
 * @param {*}      value  — the value to debounce (typically a search string)
 * @param {number} delay  — debounce delay in milliseconds (default 300)
 * @returns the debounced value
 *
 * @example
 * const [search, setSearch] = useState('')
 * const debouncedSearch = useDebounce(search, 300)
 *
 * // debouncedSearch only updates 300 ms after the user stops typing.
 * useEffect(() => {
 *   refetch({ search: debouncedSearch })
 * }, [debouncedSearch])
 */
export function useDebounce(value, delay = 300) {
  const [debounced, setDebounced] = useState(value)

  useEffect(() => {
    const timer = setTimeout(() => setDebounced(value), delay)
    return () => clearTimeout(timer)
  }, [value, delay])

  return debounced
}
