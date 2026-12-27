const express = require('express');
const router = express.Router();
const dresController = require('../controller/dres.controller');

router.post('/connect', dresController.connectDres);
router.get('/status', dresController.dresStatus);
router.get('/task', dresController.currentTask);
router.get('/verdicts', dresController.laterVerdicts);
router.post('/submit/kis', dresController.submitToDres);
router.post('/submit/vqa', dresController.submitVqaToDres);
router.post('/submit/vqa/text', dresController.submitVqaTextOnlyToDres);

module.exports = router;