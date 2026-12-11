"""Durable authenticated attachment for an already owned GUI process."""
import hmac
import json
import os
import socket
import stat

from module.webui.managed.control import endpoint, identity, peer, private, read_private, write_private


class Reconnect:
    def __init__(self, config_path, instance):
        self.config = read_private(config_path)
        if self.config['instance'] != instance or len(self.config['token']) != 64:
            raise ValueError('control file does not belong to this GUI')
        self.path = endpoint(self.config)
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(str(self.path))
        os.chmod(str(self.path), 0o600)
        self.endpoint_info = private(self.path, stat.S_ISSOCK)
        self.server.listen(2)
        self.server.settimeout(0.3)
        self.process = identity(os.getpid())
        self.client = None

    def publish(self):
        write_private(self.path.parent / 'ready.json',
                      {'instance': self.config['instance'], 'process': self.process})

    def close_fork(self):
        for connection in (self.server, self.client):
            if connection is not None and connection.fileno() >= 0:
                os.close(connection.detach())

    def serve(self, wire, gate, server, loaded, command_loop):
        while not server.should_exit:
            try:
                client, _ = self.server.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            try:
                with client:
                    self.client = client
                    self.serve_client(client, wire, gate, server, loaded, command_loop)
            except (OSError, ValueError, KeyError, TypeError):
                pass
            finally:
                self.client = None

    def serve_client(self, client, wire, gate, server, loaded, command_loop):
        client.settimeout(3)
        actual = peer(client)
        with client.makefile('r', encoding='utf-8', newline='\n') as reader:
            with client.makefile('w', encoding='utf-8', newline='\n') as writer:
                data = json.loads(reader.readline(4096))
                if (not isinstance(data, dict) or data.get('v') != 1 or data.get('op') != 'attach'
                        or data.get('instance') != self.config['instance']
                        or data.get('process') != actual or data.get('gui') != self.process
                        or not isinstance(data.get('token'), str)
                        or not hmac.compare_digest(data['token'], self.config['token'])):
                    return
                if not wire.attach(writer, loaded):
                    writer.write(json.dumps({'v': 1, 'type': 'busy', 'instance': wire.instance}) + '\n')
                    writer.flush()
                    return
                client.settimeout(None)
                command_loop(reader, wire, gate, server, retain=True)

    def close(self):
        self.server.close()
        try:
            current = self.path.lstat()
            if (current.st_dev, current.st_ino) == (self.endpoint_info.st_dev, self.endpoint_info.st_ino):
                self.path.unlink()
                ready = self.path.parent / 'ready.json'
                if ready.is_file() and not ready.is_symlink():
                    ready.unlink()
                self.path.parent.rmdir()
        except OSError:
            pass
