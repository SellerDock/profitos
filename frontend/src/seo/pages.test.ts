import { describe, expect, it } from 'vitest'
import { canonicalHost, pages, sitemap, publicRobots, privateRobots } from './pages'

describe('publiczne metadane SEO', () => {
  it('ma unikalne, krótkie tytuły i opisy bez pauzy', () => {
    for (const key of ['path', 'file', 'title', 'description'] as const) {
      expect(new Set(pages.map(page => page[key])).size).toBe(pages.length)
    }
    for (const page of pages) {
      expect(page.title.length).toBeLessThanOrEqual(60)
      expect(page.description.length).toBeLessThanOrEqual(155)
      expect(page.title + page.description).not.toContain('\u2014')
    }
    expect(canonicalHost).toBe('https://www.profitos.pl')
  })
  it('tworzy mapę i reguły robotów zgodne ze stronami', () => {
    for (const page of pages) expect(sitemap).toContain(`<loc>${canonicalHost}${page.path}</loc>`)
    expect((sitemap.match(/<loc>/g) ?? []).length).toBe(pages.length)
    expect(publicRobots).toContain(`Sitemap: ${canonicalHost}/sitemap.xml`)
    expect(publicRobots).toContain('Disallow: /api/')
    expect(privateRobots).not.toMatch(/Sitemap:|Disallow:/)
  })
})
