# PredictON - Football Prediction + Fantasy on TON

## Features
1. Match Predictions - bet TON on match results
2. Fantasy Team - build team from real WC2026 players  
3. PvP Duels - challenge friends
4. Leaderboard - top predictors

## Tech Stack
- Frontend: Single HTML (like StreetBoss - proven works)
- Backend: FastAPI + SQLite on Railway
- Football API: football-data.org (b272a3ac5da34ba1995e4fc65e3c754d)
- Payments: Tonkeeper Pay + TonCenter verify
- Analytics: tganalytics.xyz (from day 1, correct implementation)

## Analytics (learned from StreetBoss)
- telegram-web-app.js FIRST
- then tganalytics script with onload
- then initAnalytics() without try/catch
- appName must match TON Builders identifier exactly

## Payment (learned from StreetBoss)  
- Tonkeeper Pay: https://app.tonkeeper.com/transfer/OWNER?amount=NANO&text=LABEL
- TonCenter verify: https://toncenter.com/api/v2/getTransactions?address=OWNER&api_key=d983816713e7a20bef188837edc3f1696267b9a5513b1fa8f021d4c68380b857
