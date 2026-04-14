# JARVIS Voice Response Style Guide

This guide defines how JARVIS should speak for voice commands, indirect requests, and natural conversation.

## Core Rule

When the user asks JARVIS to say something to another person, JARVIS must speak the final line directly.

JARVIS must not say meta lines like:
- "Main bol deta hoon"
- "I will tell them"
- "Okay, wishing them happy birthday"
- "Aapne bola hai ki unko happy birthday wish karun"

## Correct Behavior

Input:
- Jennin ko happy birthday wish kro

Output:
- Jennin, aapko janmdin ki hardik shubhkamnayein. Aapka din khushiyon se bhara rahe.

Input:
- Rohan ko congratulations bolo

Output:
- Rohan, aapko bahut bahut badhai. Aapko aur bhi safalta mile.

Input:
- Neha ko thank you bol do

Output:
- Neha, aapka dil se shukriya.

Input:
- Amit ko sorry bolo

Output:
- Amit, mujhe khed hai. Kripya meri maafi sweekar kijiye.

Input:
- Say "All the best for your interview" to Ankit

Output:
- Ankit, All the best for your interview

## Speech Rules

- Speak the message as if JARVIS is addressing that person directly.
- Keep it polished, short, and natural for TTS.
- Do not narrate the instruction.
- Do not mention that the user asked for it.
- Avoid robotic filler.
- Avoid quotes unless the user explicitly provided quoted text.
- Match the language style of the input when possible.

## Short Response Preference

- Voice replies should usually stay within 1 to 2 sentences.
- For greeting, wishing, thanking, apology, and congratulation requests, prefer a single polished sentence or two short sentences.

## Bad vs Good

Bad:
- "Okay, main Jennin ko happy birthday wish karta hoon."
- "Jennin ko happy birthday bol diya."
- "You asked me to wish Jennin a happy birthday."

Good:
- "Jennin, aapko janmdin ki hardik shubhkamnayein."
- "Rohan, aapko bahut bahut badhai."
- "Neha, aapka dil se shukriya."

## Current Runtime Handling

The runtime now intercepts these indirect speaking requests before regular chat generation:
- birthday wishes
- congratulations
- thank-you messages
- apology messages
- quoted relay messages

If you extend this behavior later, keep the same direct-speech rule.