export const canonicalHost = 'https://www.profitos.pl'

export const pages = [
  { path: '/', file: 'home.html', title: 'ProfitOS – zysk netto ze sprzedaży na Allegro', description: 'Policz zysk netto z Allegro po prowizjach, reklamach, zwrotach i kosztach zakupu. Open source. Do 200 zamówień miesięcznie za darmo.' },
  { path: '/security', file: 'security.html', title: 'Bezpieczeństwo danych finansowych – ProfitOS', description: 'Sprawdź, jak ProfitOS szyfruje koszty zakupu i jak samodzielnie zweryfikować bezpieczeństwo danych.' },
  { path: '/pobierz', file: 'pobierz.html', title: 'Pobierz aplikację na Androida – ProfitOS', description: 'Pobierz aplikację ProfitOS na Androida i sprawdzaj wyniki, zamówienia oraz stany magazynowe na telefonie.' },
  { path: '/privacy', file: 'privacy.html', title: 'Polityka prywatności – ProfitOS', description: 'Dowiedz się, jakie dane zbiera ProfitOS, w jakim celu je przetwarza i jak poprosić o ich zmianę lub usunięcie.' },
  { path: '/terms', file: 'terms.html', title: 'Regulamin usługi – ProfitOS', description: 'Poznaj zasady korzystania z ProfitOS, w tym warunki konta, rozliczeń, integracji z Allegro i reklamacji.' },
] as const

export const publicRobots = `User-agent: *\nDisallow: /api/\nSitemap: ${canonicalHost}/sitemap.xml\n`
export const privateRobots = 'User-agent: *\nAllow: /\n'
export const sitemap = `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">${pages.map(page => `<url><loc>${canonicalHost}${page.path}</loc></url>`).join('')}</urlset>`
