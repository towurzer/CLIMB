const express = require('express');
const router = express.Router();
const aiController = require('../controller/ai.controller');

router.get('/', aiController.state);
router.post('/', aiController.start);
router.get('/:id', aiController.get);
router.post('/:id/stop', aiController.stop);

module.exports = router;
