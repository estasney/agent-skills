CREATE TABLE pedidos (
  id_pedido BIGINT PRIMARY KEY,
  valor NUMERIC(12, 2) CHECK (valor >= 0)
);
