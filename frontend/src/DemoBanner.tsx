export function DemoBanner({ provider, model }: { provider: string; model: string }) {
  // A local model is slow on the server's CPU, so say so; a hosted one needs no excuse.
  const answeredBy =
    provider === 'ollama'
      ? `Questions are answered by ${model}, a small open model running on this server's CPU, so an answer takes up to a minute.`
      : `Questions are answered by ${model}.`
  return (
    <p className="demo-banner" role="note">
      Demo of Fontes, a question-answering app over your own documents. Here it holds two fictional documents; uploads
      are off. {answeredBy} They are kept for a week, so don't type anything personal.{' '}
      <a href="https://github.com/sibprojects/fontes" target="_blank" rel="noreferrer">
        Source on GitHub
      </a>
    </p>
  )
}
