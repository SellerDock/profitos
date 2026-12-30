import { createServer } from 'vite'
import { readFile, mkdir, writeFile } from 'node:fs/promises'
const vite = await createServer({ server: { middlewareMode: true, hmr: false, ws: false }, appType: 'custom', configFile: false })
try {
  const { pages, canonicalHost, sitemap, publicRobots, privateRobots } = await vite.ssrLoadModule('/src/seo/pages.ts')
  const { render } = await vite.ssrLoadModule('/src/seo/render.tsx')
  const template = await readFile('dist/index.html', 'utf8')
  await mkdir('dist/seo', { recursive: true })
  const esc = s => s.replaceAll('&', '&amp;').replaceAll('"', '&quot;').replaceAll('<', '&lt;').replaceAll('>', '&gt;')
  for (const page of pages) {
    const body = render(page.path)
    if (!/<h1(?:\s|>)/i.test(body)) throw new Error(`Missing h1: ${page.path}`)
    const url = canonicalHost + page.path
    const tags = [ ['og:type','website'], ['og:site_name','ProfitOS'], ['og:locale','pl_PL'], ['og:title',page.title], ['og:description',page.description], ['og:url',url], ['og:image',canonicalHost + '/og.png'] ].map(([k,v]) => `<meta property="${k}" content="${esc(v)}">`).join('\n')
    const json = page.path === '/' ? `<script type="application/ld+json">${JSON.stringify({ '@context': 'https://schema.org', '@type': 'SoftwareApplication', name: 'ProfitOS', applicationCategory: 'BusinessApplication', operatingSystem: 'Web', url: canonicalHost + '/', offers: { '@type': 'Offer', price: 0, priceCurrency: 'PLN' }, sameAs: 'https://github.com/SellerDock/profitos' }).replaceAll('<', '\\u003c')}</script>` : ''
    const head = `<title>${esc(page.title)}</title>\n<meta name="description" content="${esc(page.description)}">\n<link rel="canonical" href="${esc(url)}">\n${tags}\n<meta name="twitter:card" content="summary_large_image">\n${json}`
    await writeFile(`dist/seo/${page.file}`, template.replace('<html lang="pl">', '<html lang="pl" class="theme-paragon">').replace(/<title>.*?<\/title>/, head).replace('<div id="root"></div>', `<div id="prerender">${body}</div><div id="root"></div>`))
  }
  await writeFile('dist/sitemap.xml', sitemap)
  await writeFile('dist/robots-public.txt', publicRobots)
  await writeFile('dist/robots-private.txt', privateRobots)
} finally { await vite.close() }
