/**
 * A model on a server of one's own: Ollama, LM Studio, vLLM, llama.cpp or anything else that speaks the OpenAI chat API
 * and takes pictures. On this machine nothing leaves it; with another address in CLIMB_AI_URL the frames go there.
 *
 *   CLIMB_AI_URL=http://localhost:11434/v1   where the server is, this is Ollama's address
 *   CLIMB_AI_MODEL=qwen3-vl:8b-instruct      as the server calls it; not needed if it has only one
 *   CLIMB_AI_KEY=                            only if the server asks for one
 *   CLIMB_AI_OPTIONS={"temperature":0}       added to every question, JSON
 */
const axios = require('axios');

const URL = (process.env.CLIMB_AI_URL || "http://localhost:11434/v1").replace(/\/+$/, "");
const HEADERS = process.env.CLIMB_AI_KEY ? {Authorization: `Bearer ${process.env.CLIMB_AI_KEY}`} : {};
const options = () => JSON.parse(process.env.CLIMB_AI_OPTIONS || "{}");

let onlyModel = null; // what a server with a single model calls it

const contentOf = (part) => part.jpeg
    ? {type: "image_url", image_url: {url: `data:image/jpeg;base64,${part.jpeg.toString("base64")}`}}
    : {type: "text", text: part.text};

const reasonOf = (error) => {
    const said = error.response?.data?.error;
    return String(said?.message || said || error.message).slice(0, 300);
};

module.exports = {
    models: {fast: null, strong: null, best: null},
    parallel: 2,
    sheetSide: 5,
    sheetsPerQuestion: 1, // more need a longer context
    timeout: 300,
    names: [],

    /** Why it cannot answer, null if it can. `models` are the ones that will be asked for, null for "the only one". */
    async missing(models) {
        try {
            options();
        } catch {
            return "CLIMB_AI_OPTIONS is not valid JSON";
        }
        let served;
        try {
            served = (await axios.get(`${URL}/models`, {headers: HEADERS, timeout: 5000})).data.data.map(({id}) => id);
        } catch (error) {
            console.warn(`AI picks: ${URL}/models: ${reasonOf(error)}`);
            return "The AI server does not answer, see CLIMB_AI_URL";
        }
        onlyModel = served.length === 1 ? served[0] : null;
        module.exports.names = onlyModel ? [onlyModel] : [];
        const unknown = models.some((model) => model ? !served.includes(model) && !served.includes(`${model}:latest`) : !onlyModel);
        if (!unknown) return null;
        console.warn(`AI picks: ${URL} has the models ${served.join(", ") || "(none)"}`);
        return "CLIMB_AI_MODEL is none of the AI server's models, the backend's output lists them";
    },

    async ask({model, system, parts, signal, timeout}) {
        try {
            const {data} = await axios.post(`${URL}/chat/completions`, {
                model: model || onlyModel,
                messages: [{role: "system", content: system}, {role: "user", content: parts.map(contentOf)}],
                ...options()
            }, {headers: HEADERS, signal, timeout, maxBodyLength: Infinity});
            const {message, finish_reason} = data.choices[0];
            if (finish_reason === "length") throw new Error("the answer was cut off, the model needs a longer context");
            // Some servers leave what the model thought in the answer
            return (message.content || "").replace(/<think>[\s\S]*?<\/think>/g, "");
        } catch (error) {
            throw new Error(reasonOf(error));
        }
    }
};
