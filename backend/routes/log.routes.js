const express = require('express');
const router = express.Router();
const logController = require('../controller/log.controller');

router.get('/', logController.logState);
router.post('/', logController.logInteractions);

module.exports = router;
