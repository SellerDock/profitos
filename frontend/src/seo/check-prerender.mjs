import { readFile } from 'node:fs/promises'
for (const name of ['home', 'security', 'pobierz', 'privacy', 'terms']) {
  const html = await readFile(`dist/seo/${name}.html`, 'utf8')
  for (const pattern of [/<html lang="pl" class="theme-paragon">/, /<h1(?:\s|>)/i, /<div id="prerender">/, /<div id="root"><\/div>/, /rel="canonical"/, /name="description"/, /property="og:image"/]) {
    if (!pattern.test(html)) throw new Error(`${name}: missing ${pattern}`)
  }
}
const index = await readFile('dist/index.html', 'utf8')
if (/canonical|www\.profitos\.pl/.test(index)) throw new Error('SEO metadata leaked into index.html')
