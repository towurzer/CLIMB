const path = require('path');
require('dotenv').config({path: path.resolve(__dirname, '../.env')});

// Callers append paths that start with a slash, so a URL must not end in one.
const resolveUrl = (host, port) =>
    host.startsWith('http://') || host.startsWith('https://')
        ? host.replace(/\/+$/, '')
        : `http://${host}:${port}`;

module.exports = {
    resolveUrl,
    BACKEND_URL: resolveUrl(
        process.env.BACKEND_URL || 'localhost',
        process.env.BACKEND_PORT || 8000
    ),
    SEARCH_ENGINE_URL: resolveUrl(
        process.env.SEARCH_ENGINE_URL || 'localhost',
        process.env.SEARCH_ENGINE_PORT || 5000
    ),
    // Unset means "no shared session service", which puts the AVS session store in-process (solo dev no collab)
    AVS_SESSION_SERVICE_URL: process.env.AVS_SESSION_SERVICE_URL
        ? resolveUrl(process.env.AVS_SESSION_SERVICE_URL, process.env.AVS_SESSION_PORT || 20359)
        : null
};
