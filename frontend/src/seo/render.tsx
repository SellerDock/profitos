import { renderToString } from 'react-dom/server'
import { StaticRouter } from 'react-router-dom/server'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import App from '../App'
import { ThemeProvider } from '../context/ThemeContext'
import { DeploymentProvider } from '../context/DeploymentContext'
import { setBrandConfig } from '../config/brand'

const brand = { product_name: 'ProfitOS.pl', support_email: 'support@profitos.pl', public_site_url: 'https://www.profitos.pl', app_url: 'https://app.profitos.pl' }
export function render(path: string) {
  setBrandConfig(brand)
  const client = new QueryClient()
  client.setQueryData(['public-config'], { deployment_mode: 'hosted', brand, analytics: { ga_id: null, ahrefs_key: null } })
  return renderToString(<QueryClientProvider client={client}><StaticRouter location={path}><ThemeProvider><DeploymentProvider><App prerender /></DeploymentProvider></ThemeProvider></StaticRouter></QueryClientProvider>)
}
