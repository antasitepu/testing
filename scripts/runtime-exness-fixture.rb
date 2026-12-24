#!/usr/bin/env ruby
# frozen_string_literal: true

require "base64"
require "digest/sha1"
require "json"
require "socket"
require "uri"

PORT = Integer(ARGV.fetch(0))
SYMBOL = "XAUUSD"
INTERVALS = {
  "M1" => 60_000,
  "M5" => 300_000,
  "M15" => 900_000,
  "M30" => 1_800_000,
  "H1" => 3_600_000,
  "H4" => 14_400_000,
  "D1" => 86_400_000
}.freeze

def epoch_ms
  (Time.now.to_f * 1000).to_i
end

def iso_time(ms)
  Time.at(ms / 1000.0).utc.strftime("%Y-%m-%dT%H:%M:%S+00:00")
end

def tick_time
  Time.now.utc.strftime("%Y-%m-%dT%H:%M:%S.%6NZ")
end

def candle_payload(timeframe, query)
  if query.fetch("from", "").start_with?("2000-01-01")
    return {
      candles: [{
        time: "2025-01-01T00:00:00+00:00",
        open: 4000.0,
        high: 4010.0,
        low: 3990.0,
        close: 4005.0,
        volume: 10.0
      }]
    }
  end
  duration = INTERVALS.fetch(timeframe, 60_000)
  now = epoch_ms
  open_time = ((now / duration) * duration) - duration
  {
    candles: [{
      time: iso_time(open_time),
      open: 4000.0,
      high: 4010.0,
      low: 3990.0,
      close: 4005.0,
      volume: 10.0
    }]
  }
end

def conditions_payload
  session = lambda do |mode, start, finish|
    {
      trade_mode: mode,
      week_start_time: start,
      week_end_time: finish
    }
  end
  sessions = [
    session.call("trading_disabled", "Sun, 00:00:00", "Sun, 23:01:29"),
    session.call("enabled", "Sun, 23:01:30", "Sun, 23:59:59"),
    session.call("enabled", "Fri, 00:00:00", "Fri, 21:57:59"),
    session.call("trading_disabled", "Fri, 21:58:00", "Fri, 23:59:59"),
    session.call("trading_disabled", "Sat, 00:00:00", "Sat, 23:59:59")
  ]
  %w[Mon Tue Wed Thu].each do |day|
    sessions << session.call("enabled", "#{day}, 00:00:00", "#{day}, 21:57:59")
    sessions << session.call("trading_disabled", "#{day}, 21:58:00", "#{day}, 23:00:29")
    sessions << session.call("enabled", "#{day}, 23:00:30", "#{day}, 23:59:59")
  end
  {
    instrument: SYMBOL,
    description: "Gold vs US Dollar",
    category: "Metals",
    point_digits: 3,
    trade_mode: "enabled",
    volume_min: "0.01",
    volume_step: "0.01",
    trade_sessions: sessions
  }
end

def json_response(path)
  uri = URI.parse(path)
  query = URI.decode_www_form(uri.query.to_s).to_h
  body = case uri.path
         when "/v1/trading/access-point"
           {
             access_point: "http://127.0.0.1:#{PORT}",
             account_id: query.fetch("account_id", "123456")
           }
         when %r{\A/v1/configuration/accounts/[^/]+/limits\z}
           {
             limits: {
               rest: {
                 global_account_rate: { limit: 1000, window_seconds: 1 },
                 methods: [
                   {
                     api_operation_id: "getCandleHistory",
                     rate_limit: { limit: 1000, window_seconds: 1 },
                     limits: { max_candles_per_request: 1000 }
                   },
                   {
                     api_operation_id: "getInstrumentCondition",
                     rate_limit: { limit: 1000, window_seconds: 1 },
                     limits: nil
                   },
                   {
                     api_operation_id: "getLimits",
                     rate_limit: { limit: 1000, window_seconds: 1 },
                     limits: nil
                   },
                   {
                     api_operation_id: "getAvailableInstrumentList",
                     rate_limit: { limit: 1000, window_seconds: 1 },
                     limits: nil
                   }
                 ]
               },
               websocket: {
                 global_account_limits: { max_active_connections: 5 },
                 endpoints: []
               }
             }
           }
         when %r{\A/v1/configuration/accounts/[^/]+/instruments/#{SYMBOL}/conditions\z}
           conditions_payload
         when %r{\A/v1/market-data/accounts/[^/]+/candles\z}
           candle_payload(query.fetch("timeframe", "M1"), query)
         end
  return [404, { error_message: "not found" }] unless body

  [200, body]
end

def handle_rest(socket, path)
  status, payload = json_response(path)
  body = JSON.generate(payload)
  status_line = status == 200 ? "200 OK" : "404 Not Found"
  socket.write("HTTP/1.1 #{status_line}\r\n")
  socket.write("Content-Type: application/json\r\n")
  socket.write("Content-Length: #{body.bytesize}\r\n")
  socket.write("Connection: close\r\n\r\n")
  socket.write(body)
ensure
  socket.close unless socket.closed?
end

def websocket_frame(payload)
  bytes = payload.b
  header = if bytes.bytesize < 126
             [0x81, bytes.bytesize].pack("CC")
           else
             [0x81, 126, bytes.bytesize].pack("CCn")
           end
  header + bytes
end

def tick_event
  JSON.generate(
    instrument: SYMBOL,
    bid: 4120.15,
    ask: 4120.35,
    timestamp: tick_time
  )
end

def handle_websocket(socket, headers)
  key = headers.fetch("sec-websocket-key")
  accept = Base64.strict_encode64(
    Digest::SHA1.digest("#{key}258EAFA5-E914-47DA-95CA-C5AB0DC85B11")
  )
  socket.write("HTTP/1.1 101 Switching Protocols\r\n")
  socket.write("Upgrade: websocket\r\n")
  socket.write("Connection: Upgrade\r\n")
  socket.write("Sec-WebSocket-Accept: #{accept}\r\n")
  if headers["sec-websocket-protocol"]
    socket.write("Sec-WebSocket-Protocol: exness-ws-protocol\r\n")
  end
  socket.write("\r\n")
  socket.write(websocket_frame(JSON.generate(id: "ticks-xauusd", code: 200)))
  loop do
    socket.write(websocket_frame(tick_event))
    sleep 0.4
  end
rescue Errno::EPIPE, Errno::ECONNRESET, IOError
  nil
ensure
  socket.close unless socket.closed?
end

server = TCPServer.new("127.0.0.1", PORT)
stop = proc do
  server.close rescue nil
  exit
end
Signal.trap("INT", &stop)
Signal.trap("TERM", &stop)

loop do
  socket = server.accept
  Thread.new(socket) do |client|
    request_line = client.gets
    next if request_line.nil?

    path = request_line.split.fetch(1)
    headers = {}
    while (line = client.gets)
      break if line == "\r\n"

      name, value = line.split(":", 2)
      headers[name.downcase] = value.strip if value
    end
    if headers["upgrade"]&.downcase == "websocket"
      handle_websocket(client, headers)
    else
      handle_rest(client, path)
    end
  rescue StandardError
    client.close unless client.closed?
  end
end
