const generateId = () => Math.random().toString(36).slice(2, 10)

export class PartyRoom {
  constructor(state, env) {
    this.state = state
    this.env = env
    this.sessions = new Map()
    this.voiceOn = new Set()
    this.room = {
      code: null,
      host: null,
      participants: [],
      currentState: null,
      media: null,
      shareActive: false,
      createdAt: Date.now(),
    }

    this.state.blockConcurrencyWhile(async () => {
      const stored = await this.state.storage.get('room')
      if (stored) {
        this.room = stored
        // On cold wake-up, active WebSocket sessions start empty
        this.room.participants = []
      }
    })
  }

  async fetch(request) {
    const upgradeHeader = request.headers.get('Upgrade')
    if (!upgradeHeader || upgradeHeader.toLowerCase() !== 'websocket') {
      return new Response('Expected WebSocket', { status: 426 })
    }

    const pair = new WebSocketPair()
    const [client, server] = Object.values(pair)

    server.accept()

    // Create session tracking
    const session = { id: null, name: null, joined: false, isHost: false, left: false }
    this.sessions.set(server, session)

    server.addEventListener('message', async (msg) => {
      try {
        const data = JSON.parse(msg.data)
        await this.handleMessage(server, session, data)
      } catch {
        try {
          server.send(JSON.stringify({ type: 'error', message: 'Invalid message' }))
        } catch {}
      }
    })

    server.addEventListener('close', async () => {
      const s = this.sessions.get(server)
      this.sessions.delete(server)
      if (s?.id && !s.left) {
        await this.handleDisconnect(s.id)
      }
    })

    return new Response(null, { status: 101, webSocket: client })
  }

  async handleMessage(server, session, data) {
    if (!data || typeof data.type !== 'string') return

    switch (data.type) {
      case 'join':
        await this.handleJoin(server, session, data)
        break
      case 'leave':
        await this.handleLeave(server, session)
        break
      case 'party:event': {
        const participantId = session.id
        const isHost = this.room.host?.id === participantId
        if (!isHost) break
        this.room.currentState = {
          ...data.event,
          fromParticipantId: participantId,
          timestamp: Date.now(),
        }
        await this.state.storage.put('room', this.room)
        this.broadcast(server, {
          type: 'party:event',
          event: data.event,
          fromParticipantId: participantId,
        })
        break
      }
      case 'request_sync': {
        const participantId = session.id
        const hostWs = this.findHostSession()
        if (hostWs) {
          hostWs.ws.send(JSON.stringify({
            type: 'sync_requested',
            fromParticipantId: participantId,
          }))
        } else if (this.room.currentState) {
          server.send(JSON.stringify({
            type: 'room:synced',
            currentState: this.room.currentState,
          }))
        } else {
          server.send(JSON.stringify({
            type: 'room:synced',
            currentState: null,
          }))
        }
        break
      }
      case 'share:start': {
        if (this.room.host?.id !== session.id) break
        this.room.shareActive = true
        await this.state.storage.put('room', this.room)
        this.broadcast(server, {
          type: 'share:started',
          fromParticipantId: session.id,
        })
        break
      }
      case 'share:stop': {
        if (this.room.host?.id !== session.id) break
        this.room.shareActive = false
        await this.state.storage.put('room', this.room)
        this.broadcast(server, {
          type: 'share:stopped',
          fromParticipantId: session.id,
        })
        break
      }
      case 'chat:message': {
        if (!session.joined) break
        const text = typeof data.text === 'string' ? data.text.trim().slice(0, 500) : ''
        if (!text) break
        const participantId = session.id
        this.broadcastToAll({
          type: 'chat:message',
          fromParticipantId: participantId,
          fromName: this.room.participants.find((p) => p.id === participantId)?.name || session.name || 'Unknown',
          text,
          timestamp: Date.now(),
        })
        break
      }
      case 'voice:state': {
        if (!session.joined) break
        const participantId = session.id
        const on = Boolean(data.on)
        if (on) this.voiceOn.add(participantId)
        else this.voiceOn.delete(participantId)
        this.broadcastToAll({ type: 'voice:state', fromParticipantId: participantId, on })
        break
      }
      case 'media:set': {
        if (this.room.host?.id !== session.id) break
        const media = data.media
        if (!media || typeof media.mediaType !== 'string' || !media.mediaId) break
        this.room.media = media
        this.room.currentState = null
        await this.state.storage.put('room', this.room)
        this.broadcastToAll({ type: 'new_media', media })
        break
      }
      case 'rtc:relay': {
        const target = typeof data.target === 'string' ? data.target : null
        if (!target) break
        const fromId = session.id
        for (const [ws, sessionTarget] of this.sessions) {
          if (sessionTarget.id === target && sessionTarget.joined) {
            try {
              ws.send(JSON.stringify({
                type: 'rtc:relay',
                from: fromId,
                payload: data.payload,
              }))
            } catch {}
            break
          }
        }
        break
      }
    }
  }

  async handleJoin(server, session, data) {
    const isCreator = Boolean(data.media?.isCreator)

    // Joining an existing room: Room must already exist with media
    if (!isCreator && !this.room.media) {
      server.send(JSON.stringify({
        type: 'error',
        code: 'ROOM_NOT_FOUND',
        message: 'Party room not found or has expired. Please check the code.',
      }))
      session.left = true
      server.close(1008, 'Room not found')
      return
    }

    const participantId = (typeof data.participantId === 'string' && data.participantId) || generateId()
    session.id = participantId
    session.name = (typeof data.name === 'string' && data.name.trim()) || 'Anonymous'
    session.joined = true
    this.room.code = data.roomCode

    // Role assignment:
    // Creator is always host.
    // Non-creator is always member, unless room has an existing host that is this participant.
    let role = 'member'
    if (isCreator) {
      role = 'host'
      this.room.host = { id: participantId, name: session.name }
      this.room.media = data.media
      this.room.currentState = null
    } else if (this.room.host?.id === participantId) {
      role = 'host'
    } else if (!this.room.host) {
      // If host disconnected but members are present, keep member role
      role = 'member'
    }

    session.isHost = role === 'host'

    // Prevent duplicate entries for the same participant ID
    this.room.participants = this.room.participants.filter((p) => p.id !== participantId)
    this.room.participants.push({
      id: participantId,
      name: session.name,
      joinedAt: Date.now(),
    })

    // Send room:joined event to connecting user
    server.send(JSON.stringify({
      type: 'room:joined',
      roomCode: this.room.code,
      role,
      participantId,
      isHost: role === 'host',
      media: this.room.media,
      participants: this.room.participants,
      hostId: this.room.host?.id || null,
      shareActive: Boolean(this.room.shareActive),
      voiceParticipants: [...this.voiceOn],
      currentState: role === 'member' ? this.room.currentState : null,
    }))

    // Broadcast updated state to all other participants
    this.broadcast(server, {
      type: 'room:state',
      participants: this.room.participants,
      hostId: this.room.host?.id || null,
      joined: true,
    })

    await this.state.storage.put('room', this.room)
  }

  async handleLeave(server, session) {
    session.left = true
    const participantId = session.id
    if (!participantId) return

    if (this.voiceOn.delete(participantId)) {
      this.broadcastToAll({ type: 'voice:state', fromParticipantId: participantId, on: false })
    }

    this.room.participants = this.room.participants.filter((p) => p.id !== participantId)
    this.broadcast(server, {
      type: 'room:left',
      participantId,
    })

    if (this.room.host?.id === participantId) {
      const next = this.room.participants[0]
      this.room.host = next ? { id: next.id, name: next.name } : null
      this.broadcast(server, {
        type: 'room:state',
        participants: this.room.participants,
        hostId: this.room.host?.id || null,
        newHostId: this.room.host?.id || null,
      })
      if (this.room.shareActive) {
        this.room.shareActive = false
        this.broadcastToAll({ type: 'share:stopped', fromParticipantId: participantId })
      }
    }

    // Clean up empty rooms
    if (this.room.participants.length === 0) {
      this.room.host = null
      this.room.media = null
      this.room.shareActive = false
      this.room.currentState = null
      await this.state.storage.delete('room')
    } else {
      await this.state.storage.put('room', this.room)
    }
  }

  async handleDisconnect(participantId) {
    if (!participantId) return

    if (this.voiceOn.delete(participantId)) {
      this.broadcastToAll({ type: 'voice:state', fromParticipantId: participantId, on: false })
    }

    this.room.participants = this.room.participants.filter((p) => p.id !== participantId)

    if (this.room.host?.id === participantId) {
      const next = this.room.participants[0]
      this.room.host = next ? { id: next.id, name: next.name } : null
      if (this.room.host) {
        this.broadcastToAll({
          type: 'room:state',
          participants: this.room.participants,
          hostId: this.room.host?.id || null,
          newHostId: this.room.host?.id || null,
        })
      } else {
        this.broadcastToAll({
          type: 'room:empty',
        })
      }
      if (this.room.shareActive) {
        this.room.shareActive = false
        this.broadcastToAll({ type: 'share:stopped', fromParticipantId: participantId })
      }
    } else {
      this.broadcastToAll({
        type: 'room:left',
        participantId,
      })
    }

    if (this.room.participants.length === 0) {
      this.room.host = null
      this.room.media = null
      this.room.shareActive = false
      this.room.currentState = null
      await this.state.storage.delete('room')
    } else {
      await this.state.storage.put('room', this.room)
    }
  }

  findHostSession() {
    const hostId = this.room.host?.id
    if (!hostId) return null
    for (const [ws, session] of this.sessions) {
      if (session.id === hostId && session.joined) return { ws, session }
    }
    return null
  }

  broadcast(excludeWs, message) {
    const data = JSON.stringify(message)
    for (const [ws, session] of this.sessions) {
      if (ws !== excludeWs && session.joined) {
        try { ws.send(data) } catch {}
      }
    }
  }

  broadcastToAll(message) {
    const data = JSON.stringify(message)
    for (const [ws, session] of this.sessions) {
      if (session.joined) {
        try { ws.send(data) } catch {}
      }
    }
  }
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url)

    // Health check endpoint
    if (url.pathname === '/' || url.pathname === '/health') {
      return new Response(JSON.stringify({ status: 'ok', service: 'PlayNest Party Worker' }), {
        headers: {
          'Content-Type': 'application/json',
          'Access-Control-Allow-Origin': '*',
        },
      })
    }

    const roomCode = url.pathname.match(/^\/party\/([A-Za-z0-9]+)$/)?.[1]?.toUpperCase()

    if (!roomCode) {
      return new Response('Room code required in URL path: /party/:code', { status: 400 })
    }

    const upgradeHeader = request.headers.get('Upgrade')
    if (!upgradeHeader || upgradeHeader.toLowerCase() !== 'websocket') {
      return new Response('Expected WebSocket upgrade', { status: 426 })
    }

    const id = env.PARTY_ROOMS.idFromName(roomCode)
    const stub = env.PARTY_ROOMS.get(id)
    return stub.fetch(request)
  },
}
