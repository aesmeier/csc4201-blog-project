const express = require('express');
const app = express();
app.use(express.json());

const name = process.env.SERVICE_NAME || 'service';
const prefix = process.env.API_PREFIX || '';

const health = (req, res) => res.json({ status: 'ok', service: name });

// Health checks (define these BEFORE any /:id style routes)
app.get('/healthz', health);
if (prefix) app.get(prefix + '/healthz', health);

app.get('/', (req, res) => res.send(`<h1>${name} service</h1>`));

const port = process.env.PORT || 8080;
app.listen(port, () => console.log(`${name} listening on ${port}`));
